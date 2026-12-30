import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  Boxes,
  Check,
  ChevronDown,
  CircleAlert,
  Code2,
  Database,
  FolderGit2,
  Layers3,
  Link2,
  LoaderCircle,
  Network,
  RefreshCw,
  Search,
  Send,
  Sparkles,
  X,
} from 'lucide-react';
import { BrowserRouter, Link, Route, Routes, useLocation, useSearchParams } from 'react-router-dom';
import KnotSculpture from './KnotSculpture';
import { BowlineBoot, BowlineLockup, BowlineMark } from './brand/BowlineLogo';
import RepositoryExplorer from './RepositoryExplorer';
import GroundedAnswers from './grounded/GroundedAnswers';
import CodeInspector from './inspect/CodeInspector';
import ArchitectureGraph from './graph/ArchitectureGraph';
import {
  fetchRepositoryIndexStatus,
  fetchRepositorySuggestions,
  fetchRepositoryGraph,
  importGitHubRepository,
  progressLabel,
  stopGitHubImport,
  type AnswerSource,
  type InspectionTarget,
  type QuerySession,
  type QuerySearchOrigin,
  type RepositoryGraph,
  type RepositorySymbolSuggestion,
  type UniversalQueryResponse,
} from './codeIntelligenceApi';
import './AskWorkspace.css';
import './IntelligenceLayers.css';

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || (import.meta.env.DEV ? '/api' : '')
).replace(/\/+$/, '');

type QueryResult = {
  answer: string;
  sources: AnswerSource[];
  repository?: string;
  retrieval_time_ms?: number;
  retrieval_mode?: 'vector' | 'graph' | null;
  retrieval_fallback?: string | null;
};

type RetrievalMode = 'vector' | 'graph';

type RepositoryAvailability = {
  repository: string;
  registered: boolean;
  index_usable: boolean;
};

type RepositoryAvailabilityResponse = { repositories: RepositoryAvailability[] };

const SELECTED_REPOSITORY_STORAGE_KEY = 'codebase-rag:selected-repository';
const QUERY_REQUEST_TIMEOUT_MS = 30_000;
const UNIVERSAL_QUERY_REQUEST_TIMEOUT_MS = 90_000;
const UNIVERSAL_ASK_MIN_VISIBLE_MS = 1_000;
const GITHUB_IMPORT_REQUEST_TIMEOUT_MS = 15_000;
const GITHUB_IMPORT_POLL_INTERVAL_MS = 2_000;
const GITHUB_IMPORT_MAX_DURATION_MS = 10 * 60_000;

type GitHubImportStatus = 'validating' | 'queued' | 'cloning' | 'indexing' | 'verifying' | 'completed' | 'failed' | 'cancelled' | 'paused';

type GitHubImportState = {
  url: string;
  repository: string | null;
  status: GitHubImportStatus;
  cancelToken?: string;
  stopping?: boolean;
  stopError?: string;
  message: string;
  detail?: string;
};

const githubImportStageLabels: Record<GitHubImportStatus, string> = {
  validating: 'Validating URL',
  verifying: 'Checking index',
  queued: 'Queued',
  cloning: 'Cloning repository',
  cancelled: 'Import stopped',
  paused: 'Status checks paused',
  indexing: 'Indexing repository',
  completed: 'Completed',
  failed: 'Failed',
};

const importSessionKey = 'bowline.activeGithubImport';

function restoreImport(): GitHubImportState | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(importSessionKey) ?? 'null');
    if (!saved?.repository || !saved.cancelToken) return null;
    return {
      repository: saved.repository, cancelToken: saved.cancelToken, url: '',
      status: 'queued', message: 'Checking the current import…',
    };
  } catch {
    return null;
  }
}

function layerScrollTop(target: HTMLElement) {
  const railOffset = window.matchMedia('(max-width: 880px)').matches ? 82 : 0;
  return target.getBoundingClientRect().top + window.scrollY - railOffset;
}

function scrollToLayer(id: string) {
  const target = document.getElementById(id);
  if (!target) return;
  const hash = `#${id}`;
  if (window.location.hash !== hash) {
    window.history.replaceState(window.history.state, '', hash);
  }
  window.scrollTo({ top: layerScrollTop(target), behavior: 'smooth' });
}

const samplePrompts = [
  'What is dependency injection?',
  'What is Python used for?',
  'How does a codebase RAG system work?',
];

async function askBackend(query: string, repository: string, signal: AbortSignal, retrievalMode: RetrievalMode): Promise<QueryResult> {
  const availabilityResponse = await fetch(`${API_BASE_URL}/repositories/availability`, { signal });
  if (!availabilityResponse.ok) {
    let detail = `Could not verify repository availability (${availabilityResponse.status}).`;
    try {
      const body = (await availabilityResponse.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Keep the availability status message when the backend response is not JSON.
    }
    throw new Error(detail);
  }

  const availability = (await availabilityResponse.json()) as RepositoryAvailabilityResponse;
  const repositoryAvailability = Array.isArray(availability.repositories)
    ? availability.repositories.find((item) => item.repository === repository)
    : undefined;
  if (!repositoryAvailability?.registered || !repositoryAvailability.index_usable) {
    throw new Error(`"${repository}" is not currently indexed and queryable. Select a repository with a usable index.`);
  }

  const response = await fetch(`${API_BASE_URL}/query`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, repository, agent: false, retrieval_mode: retrievalMode }),
    signal,
  });

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Keep the HTTP status message when the backend response is not JSON.
    }
    throw new Error(detail);
  }

  return (await response.json()) as QueryResult;
}

async function askUniversalBackend(query: string, signal: AbortSignal, repositoryChoice?: string | null): Promise<UniversalQueryResponse> {
  const response = await fetch(`${API_BASE_URL}/query/universal`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, ...(repositoryChoice ? { repository_choice: repositoryChoice } : {}) }),
    signal,
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Keep the status-specific message when the response is not JSON.
    }
    throw new Error(detail);
  }
  return (await response.json()) as UniversalQueryResponse;
}

type ActiveQueryRequest = {
  repository: string | null;
  origin: QuerySearchOrigin;
  controller: AbortController;
  timeoutId: number;
  timedOut: boolean;
  cancelMessage: string | null;
};

function useQueryRequest(selectedRepository: string | null) {
  const [session, setSession] = useState<QuerySession | null>(null);
  const sequence = useRef(0);
  const activeRequest = useRef<ActiveQueryRequest | null>(null);
  const repositoryRef = useRef(selectedRepository?.trim() ?? '');

  const cancelActiveRequest = (message: string, origin?: QuerySearchOrigin) => {
    const active = activeRequest.current;
    if (!active || (origin && active.origin !== origin)) return;
    active.cancelMessage = message;
    window.clearTimeout(active.timeoutId);
    active.controller.abort();
  };

  useEffect(() => {
    const nextRepository = selectedRepository?.trim() ?? '';
    if (repositoryRef.current === nextRepository) return;
    repositoryRef.current = nextRepository;

    const active = activeRequest.current;
    if (!active || active.origin !== 'repository') return;
    active.cancelMessage = 'Query cancelled because the selected repository changed.';
    window.clearTimeout(active.timeoutId);
    active.controller.abort();
  }, [selectedRepository]);

  useEffect(() => () => {
    sequence.current += 1;
    const active = activeRequest.current;
    if (!active) return;
    window.clearTimeout(active.timeoutId);
    active.controller.abort();
    activeRequest.current = null;
  }, []);

  const submitQuery = async (
    query: string,
    origin: QuerySearchOrigin,
    repository: string | null,
    retrievalMode: RetrievalMode = 'vector',
  ) => {
    const cleanQuery = query.trim();
    if (!cleanQuery) return;
    cancelActiveRequest('Previous query cancelled because a newer query was submitted.');
    const id = ++sequence.current;
    if (origin === 'repository' && !repository?.trim()) {
      setSession({
        id,
        query: cleanQuery,
        search_origin: origin,
        status: 'error',
        repository: null,
        repositories: [],
        answer: null,
        sources: [],
        error: 'Select a repository with a usable index before asking a question.',
      });
      return;
    }
    const controller = new AbortController();
    const request: ActiveQueryRequest = {
      repository,
      origin,
      controller,
      timeoutId: 0,
      timedOut: false,
      cancelMessage: null,
    };
    const requestTimeoutMs = origin === 'universal'
      ? UNIVERSAL_QUERY_REQUEST_TIMEOUT_MS
      : QUERY_REQUEST_TIMEOUT_MS;
    const timeoutMessage = `The query timed out after ${Math.round(requestTimeoutMs / 1000)} seconds. Please try again.`;
    request.timeoutId = window.setTimeout(() => {
      request.timedOut = true;
      controller.abort();
    }, requestTimeoutMs);
    activeRequest.current = request;

    const baseSession: QuerySession = {
      id,
      query: cleanQuery,
      search_origin: origin,
      status: 'loading',
      repository,
      repositories: repository ? [repository] : [],
      answer: null,
      sources: [],
      retrieval_mode: origin === 'repository' ? retrievalMode : undefined,
    };
    setSession(baseSession);
    try {
      const response = origin === 'universal'
        ? await askUniversalBackend(cleanQuery, controller.signal, repository)
        : await askBackend(cleanQuery, repository!, controller.signal, retrievalMode);
      if (id !== sequence.current) return;
      if (controller.signal.aborted) {
        setSession({ ...baseSession, status: 'error', error: request.timedOut
          ? timeoutMessage
          : request.cancelMessage ?? 'The query was cancelled.' });
        return;
      }
      if (origin === 'universal') {
        const universalResult = response as UniversalQueryResponse;
        setSession({
          ...baseSession,
          ...universalResult,
          id,
          status: 'success',
          repository: universalResult.repository ?? null,
          repositories: universalResult.repositories ?? [],
          sources: universalResult.sources ?? [],
        });
      } else {
        const scopedResult = response as QueryResult;
        setSession({
          ...baseSession,
          status: 'success',
          result_kind: scopedResult.sources.length ? 'grounded' : 'no_evidence',
          repository,
          repositories: repository ? [repository] : [],
          answer: scopedResult.answer,
          sources: scopedResult.sources,
          retrieval_mode: scopedResult.retrieval_mode ?? retrievalMode,
          retrieval_fallback: scopedResult.retrieval_fallback,
          retrieval_time_ms: scopedResult.retrieval_time_ms,
        });
      }
    } catch (requestError) {
      if (id !== sequence.current) return;
      let detail: string;
      if (request.timedOut) {
        detail = timeoutMessage;
      } else if (controller.signal.aborted) {
        detail = request.cancelMessage ?? 'The query was cancelled.';
      } else {
        detail = requestError instanceof Error ? requestError.message : 'Unable to reach the query API.';
      }
      setSession({ ...baseSession, status: 'error', error: detail });
    } finally {
      window.clearTimeout(request.timeoutId);
      if (activeRequest.current === request) activeRequest.current = null;
    }
  };

  return { session, submitQuery, cancelActiveRequest, clearSession: () => setSession(null) };
}

function AnswerPanel({
  result,
  onClose,
}: {
  result: QueryResult;
  onClose: () => void;
}) {
  return (
    <section className="answer-panel" id="answer" aria-live="polite">
      <div className="answer-heading">
        <div>
          <span className="eyebrow">GROUNDED RESPONSE</span>
          <h2>From your codebase</h2>
        </div>
        <button className="icon-button" type="button" onClick={onClose} aria-label="Close answer">
          <X size={18} />
        </button>
      </div>
      <p className="answer-copy">{result.answer}</p>
      <div className="answer-meta">
        <span>{result.repository ? `Repository · ${result.repository}` : 'Repository answer'}</span>
        {result.retrieval_mode && <span>{result.retrieval_mode === 'graph' ? 'Graph retrieval' : 'Vector retrieval'}</span>}
        {result.retrieval_fallback && <span>Graph fallback · vector results</span>}
        {typeof result.retrieval_time_ms === 'number' && (
          <span>{Math.round(result.retrieval_time_ms)} ms retrieval</span>
        )}
        <span>{result.sources.length} cited sources</span>
      </div>
      {result.sources.length > 0 && (
        <div className="source-list">
          {result.sources.map((source, index) => (
            <article className="source-card" key={`${source.metadata?.file_path ?? 'source'}-${index}`}>
              <div className="source-path">
                <span>{source.metadata?.file_path ?? 'Source file'}</span>
                {typeof source.metadata?.start_line === 'number' && (
                  <span>:{source.metadata.start_line}{source.metadata.end_line ? `–${source.metadata.end_line}` : ''}</span>
                )}
              </div>
              <pre>{source.code}</pre>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}

function Brand() {
  return (
    <Link className="brand" to="/" aria-label="Bowline — Codebase Intelligence home">
      <BowlineLockup size={52} />
    </Link>
  );
}

function SiteHeader() {
  return (
    <header className="site-header">
      <div className="header-inner">
        <Brand />
        <nav className="header-nav" aria-label="Main navigation">
          <a href="#repositories">Product</a>
          <a href="#capabilities">Features</a>
          <Link to="/query">Docs</Link>
          <a href="https://github.com/KAIFALIKHAN-RGB/Codebase-RAG-System" target="_blank" rel="noreferrer">
            GitHub <ArrowUpRight size={13} aria-hidden="true" />
          </a>
        </nav>
        <Link className="open-app" to="/query">Open App <ArrowRight size={17} /></Link>
      </div>
    </header>
  );
}

const SECTIONS = [
  { id: 'hero', label: 'Home', href: '#hero' },
  { id: 'repositories', label: 'Repositories', href: '#repositories' },
  { id: 'ask-section', label: 'Ask', href: '#ask-section' },
  { id: 'answers', label: 'Answers', href: '#answers' },
  { id: 'inspect', label: 'Inspect', href: '#inspect' },
  { id: 'graph', label: 'Graph', href: '#graph' },
];

function SectionRail() {
  const [activeSection, setActiveSection] = useState('hero');

  useEffect(() => {
    const handleScroll = () => {
      const activeLine = Math.min(window.innerHeight * 0.34, 220);
      let active = SECTIONS[0].id;
      for (const section of SECTIONS) {
        const el = document.getElementById(section.id);
        if (!el) continue;
        if (el.getBoundingClientRect().top <= activeLine) active = section.id;
        else break;
      }
      setActiveSection(active);
    };

    window.addEventListener('scroll', handleScroll, { passive: true });
    window.addEventListener('resize', handleScroll, { passive: true });
    handleScroll();
    return () => {
      window.removeEventListener('scroll', handleScroll);
      window.removeEventListener('resize', handleScroll);
    };
  }, []);

  return (
    <aside className="section-rail global-section-rail" aria-label="Page sections">
      <ol>
        {SECTIONS.map((section, index) => (
          <li className={activeSection === section.id ? 'is-active' : ''} key={section.label}>
            <a href={section.href} aria-current={activeSection === section.id ? 'location' : undefined}>
              <span className="rail-dot" aria-hidden="true" />
              <span className="rail-label"><small>{String(index + 1).padStart(2, '0')}</small>{section.label}</span>
            </a>
          </li>
        ))}
      </ol>
    </aside>
  );
}

function HeroHome({
  onSubmitQuery,
}: {
  onSubmitQuery: (query: string) => void;
}) {
  const [query, setQuery] = useState('');

  const handleSearch = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cleanQuery = query.trim();
    if (!cleanQuery) return;
    onSubmitQuery(cleanQuery);
  };

  return (
    <main className="hero-layout" id="hero">
      <section className="hero-copy" aria-labelledby="hero-title">
        <div className="hero-kicker">
          <BowlineMark size={20} variant="small" />
          <span>
            <strong>BOWLINE</strong> · CODE INTELLIGENCE<br />
            <span className="hero-kicker-tagline">UNDERSTAND HOW YOUR CODE CONNECTS.</span>
          </span>
        </div>

        <h1 id="hero-title">Ask your<br /><em>codebase</em><span className="title-period">.</span></h1>
        <p className="hero-description">
          Explore your codebases or ask a programming question.<br className="desktop-break" />
          {' '}Grounded answers include the files and lines that support them.
        </p>

        <form className="query-form" onSubmit={handleSearch} id="ask">
          <div className="search-box">
            <Search className="search-icon" size={21} strokeWidth={2} aria-hidden="true" />
            <input
              aria-label="Ask a question about your code"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Ask anything about code, architecture or software..."
              required
            />
            <button type="submit" aria-label="Send query">
              <ArrowRight size={20} />
            </button>
          </div>

          <div className="prompt-row" id="prompt-examples">
            <span className="try-label">Try</span>
            {samplePrompts.map((prompt) => (
              <button className="prompt-chip" key={prompt} type="button" onClick={() => setQuery(prompt)}>
                {prompt}
              </button>
            ))}
          </div>
        </form>

      </section>

      <div className="hero-art" aria-label="Abstract interlocking coral and lavender 3D sculpture">
        <div className="art-halo art-halo-outer" aria-hidden="true" />
        <div className="art-halo art-halo-inner" aria-hidden="true" />
        <KnotSculpture hero />
      </div>

      <aside className="hero-metrics" id="capabilities" aria-label="Bowline capabilities">
        <div className="metric-block"><strong>5</strong><span>TOP K</span></div>
        <div className="metric-block"><strong>30</strong><span>THRESHOLD</span></div>
        <p>EVERY CITATION<br />CARRIES FILE,<br />SYMBOL, AND LINES.</p>
      </aside>

      <a className="scroll-cue" href="#repositories" aria-label="Scroll to the repositories layer">
        <span>SCROLL<br />TO EXPLORE</span>
        <span className="scroll-arrow" />
      </a>
      <p className="editorial-note">UNDERSTAND<br />EXPLORE<br />BUILD FASTER</p>
    </main>
  );
}

function AskUnderstandSection({
  libraryRevision, refreshLibrary,
  selectedRepository,
  onRepositoryChange,
  session,
  onSubmitQuery,
  cancelActiveRequest,
  onClearSession,
}: {
  libraryRevision: number;
  refreshLibrary: () => void;
  selectedRepository: string | null;
  onRepositoryChange: (repository: string | null) => void;
  session: QuerySession | null;
  onSubmitQuery: (
    query: string,
    origin: QuerySearchOrigin,
    repository: string | null,
    retrievalMode: RetrievalMode,
  ) => Promise<void>;
  cancelActiveRequest: (message: string, origin?: QuerySearchOrigin) => void;
  onClearSession: () => void;
}) {
  const [query, setQuery] = useState('');
  const [availabilityResult, setAvailabilityResult] = useState<
    | { revision: number; state: 'ready'; repositories: RepositoryAvailability[] }
    | { revision: number; state: 'error'; message: string }
    | null
  >(null);
  const [availabilityRevision, setAvailabilityRevision] = useState(0);
  const [retrievalMode, setRetrievalMode] = useState<RetrievalMode>('vector');
  const [suggestionsResult, setSuggestionsResult] = useState<
    | { repository: string; status: 'ready'; suggestions: RepositorySymbolSuggestion[] }
    | { repository: string; status: 'error'; message: string }
    | null
  >(null);
  const [querySelectionError, setQuerySelectionError] = useState<string | null>(null);
  const [githubUrl, setGithubUrl] = useState('');
  const [githubImport, setGithubImport] = useState<GitHubImportState | null>(restoreImport);
  const githubImportController = useRef<AbortController | null>(null);
  const githubImportStartedAt = useRef<number | null>(null);
  const onRepositoryChangeRef = useRef(onRepositoryChange);
  const queryInputRef = useRef<HTMLTextAreaElement>(null);
  const sectionRef = useRef<HTMLElement>(null);
  const hasEnteredAsk = useRef(false);
  const cancelRequestRef = useRef(cancelActiveRequest);
  const githubImportBusy = githubImport !== null
    && ['validating', 'queued', 'cloning', 'indexing', 'paused', 'verifying'].includes(githubImport.status);
  const scopedSession = session?.search_origin === 'repository' ? session : null;
  const universalSession = session?.search_origin === 'universal' ? session : null;
  const loading = scopedSession?.status === 'loading';
  const loadingRef = useRef(loading);
  const universalLoading = universalSession?.status === 'loading';
  const busy = loading || universalLoading;
  const result = scopedSession?.status === 'success'
    ? { answer: scopedSession.answer ?? '', sources: [...scopedSession.sources], repository: scopedSession.repository ?? undefined, retrieval_time_ms: scopedSession.retrieval_time_ms, retrieval_mode: scopedSession.retrieval_mode, retrieval_fallback: scopedSession.retrieval_fallback }
    : null;
  const error = scopedSession?.status === 'error' ? scopedSession.error ?? 'The query failed.' : null;

  useEffect(() => {
    cancelRequestRef.current = cancelActiveRequest;
  }, [cancelActiveRequest]);

  useEffect(() => {
    onRepositoryChangeRef.current = onRepositoryChange;
  }, [onRepositoryChange]);

  useEffect(() => () => {
    githubImportController.current?.abort();
  }, []);

  useEffect(() => {
    loadingRef.current = loading;
  }, [loading]);

  const availabilityState = availabilityResult?.revision === availabilityRevision
    ? availabilityResult.state
    : 'loading';
  const availabilityError = availabilityResult?.revision === availabilityRevision && availabilityResult.state === 'error'
    ? availabilityResult.message
    : null;
  const availableRepositories = availabilityResult?.revision === availabilityRevision && availabilityResult.state === 'ready'
    ? availabilityResult.repositories
    : [];

  const verifyingRepository = githubImport?.status === 'verifying' ? githubImport.repository : null;
  useEffect(() => {
    const controller = new AbortController();
    let current = true;
    const revision = availabilityRevision;
    const timeoutId = window.setTimeout(() => controller.abort(), 10_000);

    void (async () => {
      try {
        const response = await fetch(`${API_BASE_URL}/repositories/availability`, { signal: controller.signal });
        if (!response.ok) {
          let detail = `Could not load repository availability (${response.status}).`;
          try {
            const body = (await response.json()) as { detail?: string };
            if (body.detail) detail = body.detail;
          } catch {
            // Keep the status-specific message for non-JSON responses.
          }
          throw new Error(detail);
        }
        const body = (await response.json()) as RepositoryAvailabilityResponse;
        if (!current) return;
        const repositories = Array.isArray(body.repositories) ? body.repositories : [];
        setAvailabilityResult({ revision, state: 'ready', repositories });
        if (verifyingRepository) {
          const usable = repositories.some(item =>
            item.repository === verifyingRepository && item.registered && item.index_usable);
          if (usable) {
            setQuerySelectionError(null);
            onRepositoryChangeRef.current(verifyingRepository);
          }
          setGithubImport({
            url: '', repository: verifyingRepository, status: usable ? 'completed' : 'failed',
            message: usable
              ? `"${verifyingRepository}" is indexed and ready for questions.`
              : 'Import finished without a usable index. No searchable chunks are available for this repository.',
          });
        }
      } catch (requestError) {
        if (!current) return;
        const message = controller.signal.aborted
          ? 'Checking repository availability timed out. Retry to check again.'
          : requestError instanceof Error
            ? requestError.message
            : 'Could not load repository availability.';
        setAvailabilityResult({ revision, state: 'error', message });
        if (verifyingRepository) {
          setGithubImport({ url: '', repository: verifyingRepository, status: 'failed', message });
        }
      } finally {
        window.clearTimeout(timeoutId);
      }
    })();
    return () => {
      current = false;
      window.clearTimeout(timeoutId);
      controller.abort();
    };
  }, [availabilityRevision, libraryRevision, verifyingRepository]);

  const queryableRepositories = availableRepositories.filter(
    (repository) => repository.registered && repository.index_usable,
  );
  const selectedAvailability = queryableRepositories.find(
    (repository) => repository.repository === selectedRepository,
  );
  const canQuery = availabilityState === 'ready' && Boolean(selectedAvailability);

  const verifyImport = useCallback((repository: string) => {
    setGithubImport({ url: '', repository, status: 'verifying', message: 'Checking for searchable content…' });
    setAvailabilityRevision(revision => revision + 1);
    refreshLibrary();
  }, [refreshLibrary]);

  useEffect(() => {
    if (!selectedRepository) return;

    const repository = selectedRepository;
    const controller = new AbortController();
    let current = true;
    const timeoutId = window.setTimeout(() => controller.abort(), 10_000);

    void fetchRepositorySuggestions(repository, controller.signal)
      .then((nextSuggestions) => {
        if (!current) return;
        setSuggestionsResult({ repository, status: 'ready', suggestions: nextSuggestions });
      })
      .catch((requestError: unknown) => {
        if (!current || controller.signal.aborted) return;
        setSuggestionsResult({
          repository,
          status: 'error',
          message: requestError instanceof Error ? requestError.message : 'Could not load indexed symbol suggestions.',
        });
      })
      .finally(() => {
        window.clearTimeout(timeoutId);
      });

    return () => {
      current = false;
      window.clearTimeout(timeoutId);
      controller.abort();
    };
  }, [selectedRepository]);

  useEffect(() => {
    const section = sectionRef.current;
    if (!section || !('IntersectionObserver' in window)) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        hasEnteredAsk.current = true;
      } else if (hasEnteredAsk.current && loadingRef.current) {
        cancelRequestRef.current('Query cancelled because you left the Ask section.', 'repository');
      }
    }, { threshold: 0.01 });
    observer.observe(section);
    return () => observer.disconnect();
  }, []);

  const focusComposer = (prompt?: string) => {
    if (prompt) setQuery(prompt);
    setQuerySelectionError(null);
    window.requestAnimationFrame(() => queryInputRef.current?.focus());
  };

  const handleGitHubImport = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cleanUrl = githubUrl.trim();
    if (!cleanUrl || githubImportBusy) return;
    githubImportController.current?.abort();
    const controller = new AbortController();
    githubImportController.current = controller;
    githubImportStartedAt.current = Date.now();
    const timeoutId = window.setTimeout(() => controller.abort(), GITHUB_IMPORT_REQUEST_TIMEOUT_MS);
    setQuerySelectionError(null);
    setGithubImport({
      url: cleanUrl,
      repository: null,
      status: 'validating',
      message: 'Checking the repository URL and import settings…',
    });
    try {
      const response = await importGitHubRepository(cleanUrl, controller.signal);
      if (githubImportController.current !== controller) return;
      if (response.already_imported || response.status === 'completed') {
        verifyImport(response.repository);
        setGithubUrl('');
        return;
      }
      if (response.cancel_token) {
        try {
          sessionStorage.setItem(importSessionKey, JSON.stringify({
            repository: response.repository, cancelToken: response.cancel_token,
          }));
        } catch { /* Stop still works until this page is refreshed. */ }
      }
      setGithubImport({
        url: cleanUrl,
        repository: response.repository,
        cancelToken: response.cancel_token ?? undefined,
        status: response.status === 'cloning' || response.status === 'indexing' ? response.status : 'queued',
        message: response.message,
      });
      setGithubUrl('');
    } catch (requestError) {
      if (githubImportController.current !== controller) return;
      const message = controller.signal.aborted
        ? 'The import request timed out. Check the repository list or try again.'
        : requestError instanceof Error
          ? requestError.message
          : 'Could not start the GitHub repository import.';
      setGithubImport({ url: cleanUrl, repository: null, status: 'failed', message });
    } finally {
      window.clearTimeout(timeoutId);
      if (githubImportController.current === controller) githubImportController.current = null;
    }
  };

  const stopImport = async () => {
    if (!githubImport?.repository || !githubImport.cancelToken || githubImport.stopping) return;
    const { repository, cancelToken } = githubImport;
    githubImportStartedAt.current = Date.now();
    setGithubImport({ ...githubImport, stopping: true, stopError: undefined,
      status: githubImport.status === 'paused' ? 'queued' : githubImport.status });
    try {
      await stopGitHubImport(repository, cancelToken);
    } catch (error) {
      setGithubImport(current => current?.cancelToken === cancelToken && current.stopping
        ? { ...current, stopping: false, stopError: error instanceof Error ? error.message : 'Could not stop import. Please retry.' }
        : current);
    }
  };

  useEffect(() => {
    const repository = githubImport?.repository;
    const status = githubImport?.status;
    if (!repository || !status || !['queued', 'cloning', 'indexing'].includes(status)) return;
    let cancelled = false;
    let timer = 0;
    githubImportStartedAt.current ??= Date.now();
    const deadline = githubImportStartedAt.current + GITHUB_IMPORT_MAX_DURATION_MS;
    const failSlowImport = () => {
      setGithubImport((current) => current && current.repository === repository
        && ['queued', 'cloning', 'indexing'].includes(current.status)
        ? {
            ...current,
            status: 'paused',
            stopping: false,
            message: 'The import may still be running. Check again or request a stop.',
          }
        : current);
    };
    const schedule = (delay: number) => {
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        failSlowImport();
        return;
      }
      timer = window.setTimeout(() => void poll(), Math.min(delay, remaining));
    };
    const poll = async () => {
      if (cancelled) return;
      const controller = new AbortController();
      const requestTimeout = window.setTimeout(() => controller.abort(), 10_000);
      try {
        const next = await fetchRepositoryIndexStatus(repository, controller.signal);
        if (cancelled) return;
        if (['completed', 'failed', 'cancelled', 'not_found'].includes(next.status)) {
          try { sessionStorage.removeItem(importSessionKey); } catch { /* Storage disabled. */ }
        }
        if (next.status === 'not_found') {
          setGithubImport({ url: '', repository, status: 'failed', message: 'The server no longer has this import record. Check your repositories before retrying.' });
          return;
        }
        if (next.status === 'cancelled') {
          setGithubImport({ url: '', repository, status: 'cancelled', message: 'You can now import another repository.' });
          return;
        }
        if (next.status === 'completed') {
          verifyImport(repository);
          return;
        }
        if (next.status === 'failed') {
          setGithubImport((current) => current && current.repository === repository
            ? {
                ...current,
                status: 'failed',
                message: 'Import failed.',
                detail: next.detail ?? 'The server did not report a reason. Check the API log and try again.',
              }
            : current);
          return;
        }
        const mapped: GitHubImportStatus = next.status === 'cloning' || next.status === 'indexing'
          ? next.status
          : 'queued';
        setGithubImport((current) => current && current.repository === repository
          ? { ...current, status: mapped, detail: progressLabel(next.progress),
              message: mapped === 'indexing' ? '' : current.message }
          : current);
        schedule(GITHUB_IMPORT_POLL_INTERVAL_MS);
      } catch (requestError) {
        if (cancelled) return;
        if (Date.now() >= deadline) {
          failSlowImport();
          return;
        }
        setGithubImport((current) => current && current.repository === repository
          ? {
              ...current,
              detail: requestError instanceof Error ? requestError.message : 'Could not check import status. Retrying…',
            }
          : current);
        schedule(GITHUB_IMPORT_POLL_INTERVAL_MS);
      } finally {
        window.clearTimeout(requestTimeout);
      }
    };
    timer = window.setTimeout(() => void poll(), 800);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [githubImport?.repository, githubImport?.status, githubImport?.stopping, verifyImport]);

  const handleQuery = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cleanQuery = query.trim();
    if (!cleanQuery) return;
    const repository = selectedRepository?.trim() ?? '';
    if (!repository || !canQuery) {
      setQuerySelectionError(
        availabilityError
          ?? (repository
            ? `"${repository}" is not currently indexed and queryable.`
            : 'Select a repository with a usable index before asking a question.'),
      );
      return;
    }
    setQuerySelectionError(null);
    await onSubmitQuery(cleanQuery, 'repository', repository, retrievalMode);
  };

  const promptIcons = [Code2, Boxes, Link2, Layers3];
  const currentSuggestions = suggestionsResult?.repository === selectedRepository && suggestionsResult.status === 'ready'
    ? suggestionsResult.suggestions
    : [];
  const suggestionsLoading = Boolean(selectedRepository) && suggestionsResult?.repository !== selectedRepository;
  const suggestionsError = suggestionsResult?.repository === selectedRepository && suggestionsResult.status === 'error'
    ? suggestionsResult.message
    : null;

  return (
    <section ref={sectionRef} id="ask-section" className="ask-page ask-integration-wrapper">
      <div className="ask-ambient-knot" aria-hidden="true"><KnotSculpture /></div>
      <div className="ask-ambient-glow ask-glow-left" aria-hidden="true" />
      <div className="ask-ambient-glow ask-glow-bottom" aria-hidden="true" />
      <div className="ask-layout ask-layout-no-sidebar">
        <main className="ask-main">
        <section className="ask-intro">
          <span className="ask-eyebrow"><span>03</span> / ASK &amp; UNDERSTAND</span>
          <h1>Ask. Understand.</h1>
          <p>Ask questions about your codebase in plain English. Get grounded answers with source citations.</p>
        </section>

        <section className="ask-toolbar">
          <label className="ask-repository-control">
            <span>Repository</span>
            <span className="ask-select-wrap">
              <Database size={17} />
              <select
                value={selectedRepository ?? ''}
                onChange={(event) => {
                  onRepositoryChange(event.target.value || null);
                  setQuerySelectionError(null);
                }}
                disabled={availabilityState === 'loading' || queryableRepositories.length === 0}
              >
                <option value="">{availabilityState === 'loading' ? 'Loading repositories…' : 'Select a repository'}</option>
                {queryableRepositories.map((repository) => (
                  <option key={repository.repository} value={repository.repository}>{repository.repository}</option>
                ))}
                {selectedRepository && !selectedAvailability && (
                  <option value={selectedRepository} disabled>{selectedRepository} · unavailable</option>
                )}
              </select>
              <ChevronDown className="ask-select-chevron" size={15} aria-hidden="true" />
            </span>
          </label>
          <div className="ask-mode-control" aria-label="Retrieval mode">
            <span className="ask-mode-label">Retrieval mode</span>
            <div className="ask-mode-switch">
              <button
                type="button"
                className={retrievalMode === 'vector' ? 'is-selected' : ''}
                aria-pressed={retrievalMode === 'vector'}
                disabled={busy}
                onClick={() => setRetrievalMode('vector')}
              >
                <Search size={15} aria-hidden="true" /> Vector
              </button>
              <button
                type="button"
                className={retrievalMode === 'graph' ? 'is-selected' : ''}
                aria-pressed={retrievalMode === 'graph'}
                disabled={busy}
                onClick={() => setRetrievalMode('graph')}
              >
                <Network size={15} aria-hidden="true" /> Graph
              </button>
            </div>
            <span className="ask-mode-note" id="ask-graph-mode-note">Graph mode follows imports between repository files.</span>
          </div>
        </section>

        <section className="ask-github-import" aria-label="Import a public GitHub repository">
          <div className="ask-github-import-heading">
            <span className="ask-github-import-icon" aria-hidden="true"><FolderGit2 size={18} /></span>
            <div>
              <strong>Import a public GitHub repository</strong>
              <span>
                Choose an indexed repository above to ask immediately, or paste a public GitHub URL to import a new one.
              </span>
            </div>
          </div>
          <form className="ask-github-import-form" onSubmit={handleGitHubImport}>
            <label className="sr-only" htmlFor="ask-github-url">Public GitHub repository URL</label>
            <input
              id="ask-github-url"
              type="text"
              inputMode="url"
              value={githubUrl}
              onChange={(event) => setGithubUrl(event.target.value)}
              placeholder="https://github.com/owner/repository"
              autoComplete="off"
              spellCheck={false}
              disabled={githubImportBusy}
              required
            />
            {githubImport?.status === 'paused' && (
              <button type="button" onClick={() => {
                githubImportStartedAt.current = Date.now();
                setGithubImport({ ...githubImport, status: 'queued', message: 'Checking the current import…' });
              }}>Check again</button>
            )}
            {githubImportBusy && githubImport?.cancelToken ? (
              <button type="button" onClick={stopImport} disabled={githubImport.stopping}>
                <X size={16} aria-hidden="true" />
                {githubImport.stopping ? 'Stopping…' : 'Stop import'}
              </button>
            ) : <button type="submit" disabled={githubImportBusy || !githubUrl.trim()}>
              {githubImportBusy
                ? <LoaderCircle size={16} className="is-spinning" aria-hidden="true" />
                : <ArrowRight size={16} aria-hidden="true" />}
              {githubImportBusy ? 'Importing…' : 'Import and index'}
            </button>}
          </form>
          {githubImport && (
            <div
              className={`ask-github-import-status tone-${githubImport.status}`}
              role={githubImport.status === 'failed' ? 'alert' : 'status'}
              aria-live="polite"
            >
              {githubImport.status === 'completed' || githubImport.status === 'cancelled'
                ? <Check size={16} aria-hidden="true" />
                : githubImport.status === 'failed' || githubImport.status === 'paused'
                  ? <CircleAlert size={16} aria-hidden="true" />
                  : <LoaderCircle size={16} className="is-spinning" aria-hidden="true" />}
              <div>
                <strong>
                  {githubImportStageLabels[githubImport.status]}
                  {githubImport.repository ? ` · ${githubImport.repository}` : ''}
                </strong>
                <span>
                  {githubImportBusy && githubImport.stopping
                    ? 'Waiting for the server to stop safely and clean up…'
                    : (githubImportBusy && githubImport.stopError) || githubImport.message}
                  {githubImport.detail ? ` ${githubImport.detail}` : ''}
                </span>
              </div>
            </div>
          )}
        </section>

        {availabilityError && (
          <div className="ask-availability-error" role="alert">
            <CircleAlert size={17} aria-hidden="true" />
            <span>{availabilityError}</span>
            <button type="button" onClick={() => setAvailabilityRevision((revision) => revision + 1)}>
              <RefreshCw size={14} aria-hidden="true" /> Retry
            </button>
          </div>
        )}
        {querySelectionError && (
          <div className="ask-query-error" role="alert">
            <CircleAlert size={17} aria-hidden="true" />
            <span>{querySelectionError}</span>
          </div>
        )}

        <section className="ask-chat-panel">
          {!result && !loading && !error && !universalLoading && (
            <div className="ask-empty-state">
              <div className="ask-welcome-mark" aria-hidden="true"><BowlineMark size={37} /></div>
              <h2>Ask anything about your codebase.</h2>
              <p>Explore, understand, and get grounded answers from your selected repository.</p>
              {!queryableRepositories.length && availabilityState === 'ready' && (
                <div className="ask-no-repository">
                  <span>No queryable repositories are available yet.</span>
                  <Link to="/repositories#repositories">Explore repositories <ArrowRight size={15} aria-hidden="true" /></Link>
                </div>
              )}
              <div className="ask-prompt-types">
                {currentSuggestions.slice(0, 4).map((suggestion, index) => {
                  const Icon = promptIcons[index % promptIcons.length];
                  return (
                  <button type="button" className="ask-prompt-type" key={`${suggestion.symbol}:${suggestion.file_path}`} onClick={() => focusComposer(suggestion.prompt)}>
                    <Icon size={22} />
                    <span><strong>{suggestion.symbol}</strong><small>{suggestion.file_path}</small></span>
                  </button>
                  );
                })}
                {suggestionsLoading && <p className="ask-symbol-suggestion-state">Finding indexed symbols…</p>}
                {suggestionsError && <p className="ask-symbol-suggestion-state">Indexed symbol suggestions are unavailable.</p>}
              </div>
            </div>
          )}
          {loading && (
            <div className="ask-loading-state" role="status" aria-live="polite">
              <span className="ask-loading-mark"><LoaderCircle size={23} aria-hidden="true" /></span>
              <strong>Following the code trail</strong>
              <span>Searching {selectedRepository} and grounding the answer in source files.</span>
              <div className="ask-progress-dots" aria-hidden="true"><i /><i /><i /></div>
            </div>
          )}
          {universalLoading && (
            <div className="ask-loading-state ask-universal-loading" role="status" aria-live="polite">
              <span className="ask-loading-mark"><LoaderCircle size={23} aria-hidden="true" /></span>
              <strong>Searching across repositories</strong>
              <span>Running universal search. The result will open in Grounded Answers.</span>
              <div className="ask-progress-dots" aria-hidden="true"><i /><i /><i /></div>
            </div>
          )}
          {error && <div className="ask-query-error" role="alert"><CircleAlert size={17} aria-hidden="true" /><span>{error}</span></div>}
          {result && <AnswerPanel result={result} onClose={onClearSession} />}

          {!result && !loading && !error && !universalLoading && (
            <div className="ask-suggestions">
              <span><Sparkles size={16} aria-hidden="true" /> Try asking</span>
              <div className="ask-suggestion-list">
                {currentSuggestions.slice(4, 7).map((suggestion) => (
                  <button type="button" key={`${suggestion.symbol}:${suggestion.file_path}`} onClick={() => focusComposer(suggestion.prompt)}>{suggestion.prompt}</button>
                ))}
              </div>
            </div>
          )}

          <form className="ask-composer" onSubmit={handleQuery}>
            <textarea
              ref={queryInputRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }}
              placeholder="Ask a question about your codebase…"
              rows={2}
            />
            <div className="ask-composer-footer">
              <span>{selectedAvailability ? `Searching ${selectedAvailability.repository}` : 'Select a repository to begin'}</span>
              <button type="submit" disabled={busy || !query.trim() || !canQuery}>
                {loading ? <LoaderCircle size={17} className="is-spinning" aria-label="Query loading" /> : <Send size={17} aria-label="Send question" />}
              </button>
            </div>
          </form>
        </section>
        </main>
      </div>
    </section>
  );
}

function HomeView({
  selectedRepository,
  onRepositoryChange,
}: {
  selectedRepository: string | null;
  onRepositoryChange: (repository: string | null) => void;
}) {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const shellRef = useRef<HTMLDivElement>(null);
  const repositoryFromUrl = searchParams.get('repository')?.trim() || null;
  const [libraryRevision, setLibraryRevision] = useState(0);
  const refreshLibrary = useCallback(() => setLibraryRevision(value => value + 1), []);
  const { session, submitQuery, cancelActiveRequest, clearSession } = useQueryRequest(selectedRepository);
  const currentSessionRef = useRef<QuerySession | null>(session);
  const pendingUniversalAskNavigation = useRef(false);
  const completedUniversalNavigation = useRef<number | null>(null);
  const askPresentationStartedAt = useRef<number | null>(null);
  const [inspectionTarget, setInspectionTarget] = useState<InspectionTarget | null>(null);
  const [graphFocus, setGraphFocus] = useState<string | null>(null);
  const [graphResult, setGraphResult] = useState<
    | { key: string; state: 'ready'; graph: RepositoryGraph }
    | { key: string; state: 'error'; message: string }
    | null
  >(null);
  const [graphRevision, setGraphRevision] = useState(0);
  const resultRepository = session?.search_origin === 'repository'
    ? session.repository
    : session?.status === 'success' && session.result_kind === 'grounded'
      ? session.repository
        ?? session.sources.find((source) => source.metadata?.repository)?.metadata?.repository
        ?? session.repositories[0]
        ?? null
    : session?.status === 'loading' || session?.status === 'error'
      ? session.repository
      : null;
  const inspectionRepository = inspectionTarget?.repository ?? (session ? resultRepository : selectedRepository);
  const graphKey = inspectionRepository ? `${inspectionRepository}:${graphRevision}` : null;
  const currentGraphResult = graphResult?.key === graphKey ? graphResult : null;
  const graphState: 'idle' | 'loading' | 'ready' | 'error' = !graphKey ? 'idle' : currentGraphResult ? currentGraphResult.state : 'loading';
  const graph = currentGraphResult?.state === 'ready' ? currentGraphResult.graph : null;
  const graphError = currentGraphResult?.state === 'error' ? currentGraphResult.message : null;

  const submitSearch = async (
    query: string,
    origin: QuerySearchOrigin,
    repository: string | null,
    retrievalMode: RetrievalMode,
  ) => {
    setInspectionTarget(null);
    setGraphFocus(null);
    if (origin === 'repository') {
      askPresentationStartedAt.current = null;
      pendingUniversalAskNavigation.current = false;
    }
    await submitQuery(query, origin, repository, retrievalMode);
  };

  useEffect(() => {
    currentSessionRef.current = session;
  }, [session]);

  useEffect(() => {
    if (!session || session.search_origin !== 'universal') return;

    if (session.status === 'loading') {
      if (!pendingUniversalAskNavigation.current) return;
      pendingUniversalAskNavigation.current = false;
      const frame = window.requestAnimationFrame(() => {
        if (currentSessionRef.current?.id !== session.id) return;
        scrollToLayer('ask-section');
      });
      return () => window.cancelAnimationFrame(frame);
    }

    if (completedUniversalNavigation.current === session.id) return;
    completedUniversalNavigation.current = session.id;
    if (pendingUniversalAskNavigation.current) {
      pendingUniversalAskNavigation.current = false;
      window.requestAnimationFrame(() => {
        if (currentSessionRef.current?.id !== session.id) return;
        scrollToLayer('ask-section');
      });
    }

    const askStartedAt = askPresentationStartedAt.current;
    askPresentationStartedAt.current = null;
    const remainingAskDisplay = askStartedAt === null
      ? 0
      : Math.max(0, UNIVERSAL_ASK_MIN_VISIBLE_MS - (performance.now() - askStartedAt));
    let frame = 0;
    const timeoutId = window.setTimeout(() => {
      frame = window.requestAnimationFrame(() => {
        if (currentSessionRef.current?.id !== session.id) return;
        scrollToLayer('answers');
      });
    }, remainingAskDisplay);
    return () => {
      window.clearTimeout(timeoutId);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [session]);

  useEffect(() => {
    if (!inspectionRepository || !graphKey) return;

    const controller = new AbortController();
    const key = graphKey;
    void (async () => {
      try {
        const next = await fetchRepositoryGraph(inspectionRepository, controller.signal);
        if (controller.signal.aborted) return;
        setGraphResult({ key, state: 'ready', graph: next });
      } catch (requestError) {
        if (controller.signal.aborted) return;
        setGraphResult({
          key,
          state: 'error',
          message: requestError instanceof Error ? requestError.message : 'Could not load the dependency graph.',
        });
      }
    })();

    return () => controller.abort();
  }, [inspectionRepository, graphKey]);

  const handleHeroSubmission = (query: string) => {
    pendingUniversalAskNavigation.current = true;
    askPresentationStartedAt.current = performance.now();
    void submitSearch(query, 'universal', null, 'vector');
  };

  const handleAskAgain = () => {
    scrollToLayer('ask-section');
  };

  const handleRetryQuery = () => {
    if (!session) return;
    if (session.search_origin === 'universal') {
      pendingUniversalAskNavigation.current = true;
      askPresentationStartedAt.current = performance.now();
      void submitSearch(session.query, 'universal', null, 'vector');
    } else {
      void submitSearch(session.query, 'repository', session.repository, session.retrieval_mode ?? 'vector');
    }
  };

  const handleRepositoryChange = (repository: string | null) => {
    const current = selectedRepository?.trim().toLowerCase() ?? '';
    const next = repository?.trim().toLowerCase() ?? '';
    if (current === next) return;
    if (location.pathname === '/query' && repositoryFromUrl) {
      const params = new URLSearchParams(searchParams);
      if (repository) params.set('repository', repository);
      else params.delete('repository');
      setSearchParams(params, { replace: true, preventScrollReset: true });
    }
    onRepositoryChange(repository);
  };

  const handleChooseRepository = (query: string, repository: string) => {
    pendingUniversalAskNavigation.current = false;
    askPresentationStartedAt.current = null;
    handleRepositoryChange(repository);
    void submitSearch(query, 'universal', repository, 'vector');
  };

  const handleInspectSource = (target: InspectionTarget) => {
    const repository = target.repository || inspectionRepository || '';
    if (!repository) return;
    setInspectionTarget({ ...target, repository });
    setGraphFocus(target.filePath);
    window.requestAnimationFrame(() => scrollToLayer('inspect'));
  };

  const handleInspectFile = (filePath: string) => {
    if (!inspectionRepository) return;
    setInspectionTarget((current) =>
      current && current.repository === inspectionRepository && current.filePath === filePath
        ? current
        : { repository: inspectionRepository, filePath },
    );
    setGraphFocus(filePath);
    window.requestAnimationFrame(() => scrollToLayer('inspect'));
  };

  const handleExploreGraph = (filePath?: string) => {
    if (filePath) setGraphFocus(filePath);
    window.requestAnimationFrame(() => scrollToLayer('graph'));
  };

  useEffect(() => {
    if (location.pathname === '/query' && repositoryFromUrl) {
      onRepositoryChange(repositoryFromUrl);
    }
  }, [location.pathname, onRepositoryChange, repositoryFromUrl]);

  useEffect(() => {
    const hashTarget = location.hash.slice(1);
    const knownTargets = ['hero', 'repositories', 'ask-section', 'answers', 'inspect', 'graph'];
    const targetId = knownTargets.includes(hashTarget)
      ? hashTarget
      : location.pathname === '/repositories'
        ? 'repositories'
        : location.pathname === '/query'
          ? 'ask-section'
          : location.pathname === '/answers'
            ? 'answers'
            : location.pathname === '/inspect'
              ? 'inspect'
              : location.pathname === '/graph'
                ? 'graph'
                : null;
    if (!targetId) return;

    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(targetId);
      if (!target) return;
      window.scrollTo({ top: layerScrollTop(target), behavior: 'smooth' });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [location.hash, location.pathname]);

  useEffect(() => {
    let rafId: number | null = null;
    const handleScroll = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = null;
        if (!shellRef.current) return;
        const scrollY = window.scrollY;
        const maxScroll = document.documentElement.scrollHeight - window.innerHeight;
        const progress = maxScroll > 0 ? Math.max(0, Math.min(1, scrollY / maxScroll)) : 0;
        shellRef.current.style.setProperty('--scroll-progress', progress.toFixed(4));
        shellRef.current.style.setProperty('--scroll-y', `${Math.round(scrollY)}px`);
      });
    };

    window.addEventListener('scroll', handleScroll, { passive: true });
    handleScroll();
    return () => {
      window.removeEventListener('scroll', handleScroll);
      if (rafId !== null) window.cancelAnimationFrame(rafId);
    };
  }, []);

  return (
    <div className="site-shell" ref={shellRef}>
      <div className="ambient-field" aria-hidden="true">
        <span className="ambient-glow glow-lavender" />
        <span className="ambient-glow glow-lime" />
        <span className="ambient-glow glow-coral" />
        <span className="ambient-corner-orb corner-lavender" />
        <span className="ambient-corner-orb corner-coral" />
      </div>

      <SiteHeader />
      <SectionRail />
      <HeroHome
        onSubmitQuery={handleHeroSubmission}
      />
      <RepositoryExplorer selectedRepository={selectedRepository} onRepositoryChange={handleRepositoryChange}
        libraryRevision={libraryRevision} refreshLibrary={refreshLibrary} />
      <AskUnderstandSection
        libraryRevision={libraryRevision} refreshLibrary={refreshLibrary}
        selectedRepository={selectedRepository}
        onRepositoryChange={handleRepositoryChange}
        session={session}
        onSubmitQuery={submitSearch}
        cancelActiveRequest={cancelActiveRequest}
        onClearSession={clearSession}
      />
      <GroundedAnswers
        session={session}
        selectedRepository={selectedRepository}
        onAskAgain={handleAskAgain}
        onRetry={handleRetryQuery}
        onInspectSource={handleInspectSource}
        onExploreGraph={handleExploreGraph}
        onChooseRepository={handleChooseRepository}
      />
      <CodeInspector
        selectedRepository={inspectionRepository}
        target={inspectionTarget}
        graph={graph}
        graphState={graphState}
        onTargetChange={setInspectionTarget}
        onExploreGraph={handleExploreGraph}
        onRetryGraph={() => setGraphRevision((revision) => revision + 1)}
      />
      <ArchitectureGraph
        key={`${inspectionRepository ?? 'none'}:${graphRevision}:${graphState}`}
        repository={inspectionRepository}
        graph={graph}
        state={graphState}
        error={graphError}
        onRetry={() => setGraphRevision((revision) => revision + 1)}
        onInspectFile={handleInspectFile}
        focusFile={graphFocus}
      />
    </div>
  );
}


export function App() {
  const [selectedRepository, setSelectedRepository] = useState<string | null>(() => {
    try {
      return window.localStorage.getItem(SELECTED_REPOSITORY_STORAGE_KEY);
    } catch {
      return null;
    }
  });

  useEffect(() => {
    try {
      if (selectedRepository) {
        window.localStorage.setItem(SELECTED_REPOSITORY_STORAGE_KEY, selectedRepository);
      } else {
        window.localStorage.removeItem(SELECTED_REPOSITORY_STORAGE_KEY);
      }
    } catch {
      // Keep repository selection usable when browser storage is unavailable.
    }
  }, [selectedRepository]);

  return (
    <BrowserRouter>
      <BowlineBoot ready />
      <Routes>
        {/* Every supported path is the same single-page experience. One route
            keeps the mounted query context alive when header links navigate. */}
        <Route path="*" element={<HomeView selectedRepository={selectedRepository} onRepositoryChange={setSelectedRepository} />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;

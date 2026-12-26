import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent, type KeyboardEvent } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Database,
  FileCode2,
  FolderGit2,
  GitBranch,
  GitFork,
  LoaderCircle,
  RefreshCw,
  Search,
  Star,
  Waypoints,
} from 'lucide-react';

type RepositoryDetail = {
  repository: string;
  registered: boolean;
  index_usable: boolean;
  status: 'queued' | 'indexing' | 'completed' | 'failed' | 'not_found' | string;
  file_count: number;
  chunk_count: number;
};

type RepositoryDetailsResponse = { repositories: RepositoryDetail[] };
type RepositoryAvailability = { repository: string; registered: boolean; index_usable: boolean };
type RepositoryAvailabilityResponse = { repositories: RepositoryAvailability[] };
type PendingIndex = { repository: string; status: string; startedAt: number };
type PublicRepository = {
  name: string;
  full_name: string;
  html_url: string;
  description: string | null;
  language: string | null;
  stargazers_count: number;
  forks_count: number;
  fork: boolean;
};
type CarouselRepository = {
  repository: string;
  local?: RepositoryDetail;
  publicRepository?: PublicRepository;
};

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || (import.meta.env.DEV ? '/api' : '')
).replace(/\/+$/, '');
const GITHUB_OWNER = import.meta.env.VITE_GITHUB_OWNER || 'KAIFALIKHAN-RGB';
const GITHUB_REQUEST_TIMEOUT_MS = 12_000;
const INDEX_STATUS_REQUEST_TIMEOUT_MS = 10_000;
const INDEX_STATUS_MAX_DURATION_MS = 10 * 60_000;

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (body.detail) return body.detail;
  } catch {
    // Use the status text when the API did not return JSON.
  }
  return `Request failed (${response.status}).`;
}

async function fetchRepositoryDetails(): Promise<RepositoryDetail[]> {
  const response = await fetch(`${API_BASE_URL}/repositories/details`);
  if (!response.ok) throw new Error(await readError(response));
  const body = (await response.json()) as RepositoryDetailsResponse;
  return Array.isArray(body.repositories) ? body.repositories : [];
}

async function fetchRepositoryAvailability(): Promise<RepositoryAvailability[]> {
  const response = await fetch(`${API_BASE_URL}/repositories/availability`);
  if (!response.ok) throw new Error(await readError(response));
  const body = (await response.json()) as RepositoryAvailabilityResponse;
  return Array.isArray(body.repositories) ? body.repositories : [];
}

async function fetchIndexStatus(repository: string, timeoutMs = INDEX_STATUS_REQUEST_TIMEOUT_MS): Promise<string> {
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${API_BASE_URL}/index/status/${encodeURIComponent(repository)}`, {
      signal: controller.signal,
    });
    if (response.status === 404) return 'not_found';
    if (!response.ok) throw new Error(await readError(response));
    const body = (await response.json()) as { status?: string };
    return body.status ?? 'not_found';
  } catch (requestError) {
    if (controller.signal.aborted) throw new Error('Timed out while checking indexing status.');
    throw requestError;
  } finally {
    window.clearTimeout(timeoutId);
  }
}

async function fetchPublicRepositories(): Promise<PublicRepository[]> {
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), GITHUB_REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(
      `https://api.github.com/users/${encodeURIComponent(GITHUB_OWNER)}/repos?per_page=100&sort=updated&type=owner`,
      { headers: { Accept: 'application/vnd.github+json' }, signal: controller.signal },
    );
    const rateLimitRemaining = response.headers.get('x-ratelimit-remaining');
    if (response.status === 429 || (response.status === 403 && rateLimitRemaining === '0')) {
      const resetAt = Number(response.headers.get('x-ratelimit-reset'));
      const resetMessage = Number.isFinite(resetAt) && resetAt > 0
        ? ` Try again after ${new Date(resetAt * 1000).toLocaleTimeString()}.`
        : ' Try again later.';
      throw new Error(`GitHub rate limit reached.${resetMessage}`);
    }
    if (!response.ok) throw new Error(await readError(response));
    const body = (await response.json()) as PublicRepository[];
    return Array.isArray(body) ? body.filter((repository) => !repository.fork) : [];
  } catch (requestError) {
    if (controller.signal.aborted) {
      throw new Error('Loading public GitHub repositories timed out. Local repositories remain available.');
    }
    throw requestError;
  } finally {
    window.clearTimeout(timeoutId);
  }
}

function describeRequestError(requestError: unknown, fallback: string) {
  if (requestError instanceof TypeError) {
    return 'Could not reach the API. Check that it is running and that the frontend API URL is correct.';
  }
  return requestError instanceof Error ? requestError.message : fallback;
}

function describeGithubRequestError(requestError: unknown) {
  if (requestError instanceof TypeError) {
    return 'Could not reach GitHub. Check the network and try again; local repositories remain available.';
  }
  return requestError instanceof Error ? requestError.message : 'Unable to load public GitHub repositories.';
}

function getStatus(repository: RepositoryDetail) {
  if (repository.status === 'queued' || repository.status === 'indexing') {
    return { label: 'Indexing', tone: 'working' };
  }
  if (repository.status === 'failed') return { label: 'Index failed', tone: 'failed' };
  if (repository.index_usable) return { label: 'Indexed', tone: 'ready' };
  return { label: 'Not indexed', tone: 'idle' };
}

function getCarouselStatus(entry: CarouselRepository, localDataAvailable: boolean) {
  if (entry.local) return getStatus(entry.local);
  if (!localDataAvailable) return { label: 'Local status unavailable', tone: 'idle' };
  return { label: 'Not indexed locally', tone: 'idle' };
}

const numberFormat = new Intl.NumberFormat();

function Repository3DArt({ name, isSelected }: { name: string; isSelected: boolean }) {
  const nameLower = name.toLowerCase();

  // 1. Bowline: intertwined glossy coral and lavender loops
  if (nameLower.includes('rag') || nameLower.includes('codebase')) {
    return (
      <div className={`card-3d-art-wrapper art-knot ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="ragCoral" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#ff8593" />
              <stop offset="50%" stopColor="#f2556d" />
              <stop offset="100%" stopColor="#a81e35" />
            </linearGradient>
            <linearGradient id="ragLav" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#e3c7ff" />
              <stop offset="50%" stopColor="#a974f4" />
              <stop offset="100%" stopColor="#5d28b3" />
            </linearGradient>
            <filter id="ragGlow" x="-20%" y="-20%" width="140%" height="140%">
              <feGaussianBlur stdDeviation="6" result="blur" />
              <feComposite in="SourceGraphic" in2="blur" operator="over" />
            </filter>
          </defs>
          <path d="M 60,100 C 60,40 140,40 140,100 C 140,160 60,160 60,100 Z" fill="none" stroke="url(#ragCoral)" strokeWidth="22" strokeLinecap="round" filter="url(#ragGlow)" transform="rotate(-25 100 100)" />
          <path d="M 100,60 C 160,60 160,140 100,140 C 40,140 40,60 100,60 Z" fill="none" stroke="url(#ragLav)" strokeWidth="22" strokeLinecap="round" filter="url(#ragGlow)" transform="rotate(35 100 100)" style={{ mixBlendMode: 'screen' }} />
        </svg>
      </div>
    );
  }

  // 2. Python learning repositories: Organic lavender sculptural knots
  if (nameLower.includes('python') || nameLower.includes('learn') || nameLower.includes('course') || nameLower.includes('tutorial')) {
    return (
      <div className={`card-3d-art-wrapper art-python-knot ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="pyKnotGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#f3e6ff" />
              <stop offset="40%" stopColor="#c084fc" />
              <stop offset="100%" stopColor="#6b21a8" />
            </linearGradient>
            <linearGradient id="pyKnotAccent" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#fef08a" />
              <stop offset="100%" stopColor="#ca8a04" />
            </linearGradient>
          </defs>
          <path d="M 50,100 Q 100,20 150,100 T 50,100" fill="none" stroke="url(#pyKnotGrad)" strokeWidth="28" strokeLinecap="round" />
          <circle cx="100" cy="100" r="16" fill="url(#pyKnotAccent)" />
        </svg>
      </div>
    );
  }

  // 3. FastAPI / backend / web repositories: Translucent torus loops with lime accents
  if (nameLower.includes('fastapi') || nameLower.includes('api') || nameLower.includes('backend') || nameLower.includes('server')) {
    return (
      <div className={`card-3d-art-wrapper art-torus ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="torusGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#f1d6ff" />
              <stop offset="50%" stopColor="#a86add" />
              <stop offset="100%" stopColor="#4d2182" />
            </linearGradient>
            <linearGradient id="accentLime" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#facc15" />
              <stop offset="50%" stopColor="#a3e635" />
              <stop offset="100%" stopColor="#4d7c0f" />
            </linearGradient>
          </defs>
          <ellipse cx="100" cy="100" rx="68" ry="38" fill="none" stroke="url(#torusGrad)" strokeWidth="26" transform="rotate(-22 100 100)" />
          <circle cx="142" cy="68" r="16" fill="url(#accentLime)" />
        </svg>
      </div>
    );
  }

  // 4. LangChain / AI / Agent repositories: Faceted glass crystal geometric structure
  if (nameLower.includes('langchain') || nameLower.includes('ai') || nameLower.includes('agent') || nameLower.includes('llm') || nameLower.includes('gpt')) {
    return (
      <div className={`card-3d-art-wrapper art-gem ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="gemGrad1" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#e9d5ff" />
              <stop offset="100%" stopColor="#7e22ce" />
            </linearGradient>
            <linearGradient id="gemGrad2" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stopColor="#fda4af" />
              <stop offset="100%" stopColor="#e11d48" />
            </linearGradient>
          </defs>
          <polygon points="100,25 160,70 135,155 65,155 40,70" fill="url(#gemGrad1)" opacity="0.95" />
          <polygon points="100,25 160,70 100,105 40,70" fill="rgba(255,255,255,0.4)" />
          <polygon points="100,105 160,70 135,155" fill="url(#gemGrad2)" opacity="0.85" />
        </svg>
      </div>
    );
  }

  // 5. Streamlit / frontend / UI repositories: Stacked glossy coral forms
  if (nameLower.includes('streamlit') || nameLower.includes('ui') || nameLower.includes('frontend') || nameLower.includes('app') || nameLower.includes('web')) {
    return (
      <div className={`card-3d-art-wrapper art-stacked ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="coralPill" x1="0%" y1="0%" x2="100%" y2="0%">
              <stop offset="0%" stopColor="#fca5a5" />
              <stop offset="100%" stopColor="#dc2626" />
            </linearGradient>
            <linearGradient id="purpPill" x1="0%" y1="0%" x2="100%" y2="0%">
              <stop offset="0%" stopColor="#d8b4fe" />
              <stop offset="100%" stopColor="#7e22ce" />
            </linearGradient>
          </defs>
          <rect x="35" y="55" width="130" height="38" rx="19" fill="url(#coralPill)" transform="rotate(-12 100 74)" />
          <rect x="30" y="105" width="140" height="40" rx="20" fill="url(#purpPill)" transform="rotate(8 100 125)" />
        </svg>
      </div>
    );
  }

  // 6. Security / Crypto / Auth repositories: Glossy interlocking security shield & orb
  if (nameLower.includes('security') || nameLower.includes('auth') || nameLower.includes('crypto') || nameLower.includes('lock')) {
    return (
      <div className={`card-3d-art-wrapper art-shield ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="shieldGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#a7f3d0" />
              <stop offset="50%" stopColor="#059669" />
              <stop offset="100%" stopColor="#064e3b" />
            </linearGradient>
            <radialGradient id="shieldOrb" cx="35%" cy="35%" r="65%">
              <stop offset="0%" stopColor="#fef08a" />
              <stop offset="100%" stopColor="#ca8a04" />
            </radialGradient>
          </defs>
          <path d="M 100,30 L 150,60 V 110 C 150,150 100,175 100,175 C 100,175 50,150 50,110 V 60 Z" fill="url(#shieldGrad)" opacity="0.9" />
          <circle cx="100" cy="95" r="22" fill="url(#shieldOrb)" />
        </svg>
      </div>
    );
  }

  // 7. Data / Pipeline / DB repositories: Glossy stacked cylindrical disk structure
  if (nameLower.includes('data') || nameLower.includes('db') || nameLower.includes('store') || nameLower.includes('pipeline') || nameLower.includes('sql')) {
    return (
      <div className={`card-3d-art-wrapper art-cylinder ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="diskGrad1" x1="0%" y1="0%" x2="100%" y2="0%">
              <stop offset="0%" stopColor="#67e8f9" />
              <stop offset="100%" stopColor="#0284c7" />
            </linearGradient>
            <linearGradient id="diskGrad2" x1="0%" y1="0%" x2="100%" y2="0%">
              <stop offset="0%" stopColor="#c084fc" />
              <stop offset="100%" stopColor="#7e22ce" />
            </linearGradient>
          </defs>
          <ellipse cx="100" cy="65" rx="55" ry="22" fill="url(#diskGrad1)" />
          <path d="M 45,65 V 95 C 45,107 155,107 155,95 V 65 Z" fill="url(#diskGrad1)" opacity="0.8" />
          <ellipse cx="100" cy="125" rx="55" ry="22" fill="url(#diskGrad2)" />
          <path d="M 45,125 V 155 C 45,167 155,167 155,155 V 125 Z" fill="url(#diskGrad2)" opacity="0.8" />
        </svg>
      </div>
    );
  }

  // 8. Deterministic fallback for all other repositories based on hash code
  const charCodeSum = name.split('').reduce((acc, char) => acc + char.charCodeAt(0), 0);
  const variant = charCodeSum % 3;

  if (variant === 0) {
    return (
      <div className={`card-3d-art-wrapper art-helix ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <linearGradient id="helix1" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#f472b6" />
              <stop offset="100%" stopColor="#9d174d" />
            </linearGradient>
            <linearGradient id="helix2" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#a78bfa" />
              <stop offset="100%" stopColor="#4c1d95" />
            </linearGradient>
          </defs>
          <path d="M 60,40 Q 140,80 60,120 T 140,160" fill="none" stroke="url(#helix1)" strokeWidth="22" strokeLinecap="round" />
          <path d="M 140,40 Q 60,80 140,120 T 60,160" fill="none" stroke="url(#helix2)" strokeWidth="22" strokeLinecap="round" opacity="0.85" />
        </svg>
      </div>
    );
  }

  if (variant === 1) {
    return (
      <div className={`card-3d-art-wrapper art-orb-ring ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
        <svg viewBox="0 0 200 200" className="art-svg-3d">
          <defs>
            <radialGradient id="centralOrb" cx="35%" cy="35%" r="65%">
              <stop offset="0%" stopColor="#fde047" />
              <stop offset="60%" stopColor="#ea580c" />
              <stop offset="100%" stopColor="#9a3412" />
            </radialGradient>
            <linearGradient id="ringGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#e9d5ff" />
              <stop offset="100%" stopColor="#6b21a8" />
            </linearGradient>
          </defs>
          <ellipse cx="100" cy="100" rx="72" ry="28" fill="none" stroke="url(#ringGrad)" strokeWidth="20" transform="rotate(-30 100 100)" />
          <circle cx="100" cy="100" r="38" fill="url(#centralOrb)" />
        </svg>
      </div>
    );
  }

  return (
    <div className={`card-3d-art-wrapper art-tri-cubes ${isSelected ? 'is-selected' : ''}`} aria-hidden="true">
      <svg viewBox="0 0 200 200" className="art-svg-3d">
        <defs>
          <linearGradient id="cubeG1" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#a5f3fc" />
            <stop offset="100%" stopColor="#0891b2" />
          </linearGradient>
          <linearGradient id="cubeG2" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#fbcfe8" />
            <stop offset="100%" stopColor="#be185d" />
          </linearGradient>
        </defs>
        <rect x="50" y="50" width="60" height="60" rx="14" fill="url(#cubeG1)" transform="rotate(15 80 80)" />
        <rect x="90" y="90" width="60" height="60" rx="14" fill="url(#cubeG2)" transform="rotate(-20 120 120)" opacity="0.9" />
      </svg>
    </div>
  );
}
function useIntersectionObserver(options: IntersectionObserverInit = {}) {
  const [hasIntersected, setHasIntersected] = useState(false);
  const ref = useRef<HTMLElement>(null);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;

    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        setHasIntersected(true);
        observer.unobserve(element);
      }
    }, options);

    observer.observe(element);
    return () => observer.disconnect();
  }, [options]);

  return { ref, hasIntersected };
}

export default function RepositoryExplorer({
  selectedRepository: selectedRepositoryName,
  onRepositoryChange,
}: {
  selectedRepository: string | null;
  onRepositoryChange: (repository: string | null) => void;
}) {
  const { ref: sectionRef, hasIntersected } = useIntersectionObserver({ threshold: 0.1 });
  const [repositories, setRepositories] = useState<RepositoryDetail[]>([]);
  const [publicRepositories, setPublicRepositories] = useState<PublicRepository[]>([]);
  const [localDataAvailable, setLocalDataAvailable] = useState(false);
  const [githubLoading, setGithubLoading] = useState(true);
  const [githubError, setGithubError] = useState<string | null>(null);
  const [carouselPosition, setCarouselPosition] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [path, setPath] = useState('');
  const [startingIndex, setStartingIndex] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [pendingIndex, setPendingIndex] = useState<PendingIndex | null>(null);
  const [deletingRepository, setDeletingRepository] = useState<string | null>(null);
  const deleteInProgress = useRef(false);
  const selectedRepositoryRef = useRef(selectedRepositoryName);

  useEffect(() => {
    selectedRepositoryRef.current = selectedRepositoryName;
  }, [selectedRepositoryName]);

  const loadRepositoryDetails = useCallback(async () => {
    try {
      const next = await fetchRepositoryDetails();
      setRepositories(next);
      setLocalDataAvailable(true);
      setError(null);
      return next;
    } catch (requestError) {
      setLocalDataAvailable(false);
      setError(describeRequestError(requestError, 'Unable to load repositories.'));
      return null;
    }
  }, []);

  const refreshRepositories = useCallback(async (showLoading = false) => {
    if (showLoading) setLoading(true);
    setRefreshing(!showLoading);
    try {
      return await loadRepositoryDetails();
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [loadRepositoryDetails]);

  const refreshGitHubRepositories = useCallback(async () => {
    try {
      const next = await fetchPublicRepositories();
      setPublicRepositories(next);
      setGithubError(null);
    } catch (requestError) {
      setGithubError(describeGithubRequestError(requestError));
    } finally {
      setGithubLoading(false);
    }
  }, []);

  const handleRepositoryRefresh = async () => {
    const next = await refreshRepositories();
    if (!next || pendingIndex?.status !== 'timed_out') return;

    const currentRepository = next.find(
      (repository) => repository.repository.toLowerCase() === pendingIndex.repository.toLowerCase(),
    );
    if (!currentRepository) {
      setPendingIndex((current) => current?.repository === pendingIndex.repository
        ? { ...current, status: 'not_found' }
        : current);
      return;
    }
    if (currentRepository.status === 'completed') {
      setPendingIndex((current) => current?.repository === pendingIndex.repository ? null : current);
      return;
    }
    setPendingIndex((current) => current?.repository === pendingIndex.repository
      ? {
          ...current,
          status: currentRepository.status,
          startedAt: ['queued', 'indexing'].includes(currentRepository.status) ? Date.now() : current.startedAt,
        }
      : current);
  };

  useEffect(() => {
    let current = true;
    void (async () => {
      try {
        const next = await fetchRepositoryDetails();
        if (!current) return;
        setRepositories(next);
        setLocalDataAvailable(true);
        setError(null);
      } catch (requestError) {
        if (!current) return;
        setLocalDataAvailable(false);
        setError(describeRequestError(requestError, 'Unable to load repositories.'));
      } finally {
        if (current) setLoading(false);
      }
    })();
    return () => { current = false; };
  }, []);

  useEffect(() => {
    let current = true;
    void (async () => {
      try {
        const next = await fetchPublicRepositories();
        if (!current) return;
        setPublicRepositories(next);
        setGithubError(null);
      } catch (requestError) {
        if (!current) return;
        setGithubError(describeGithubRequestError(requestError));
      } finally {
        if (current) setGithubLoading(false);
      }
    })();
    return () => { current = false; };
  }, []);

  const indexingInProgress = repositories.some(
    (repository) => repository.status === 'queued' || repository.status === 'indexing',
  );

  useEffect(() => {
    if (!indexingInProgress) return;
    const startedAt = Date.now();
    const interval = window.setInterval(() => {
      if (Date.now() - startedAt >= INDEX_STATUS_MAX_DURATION_MS) {
        window.clearInterval(interval);
        return;
      }
      void refreshRepositories();
    }, 5000);
    const timeout = window.setTimeout(() => window.clearInterval(interval), INDEX_STATUS_MAX_DURATION_MS);
    return () => {
      window.clearInterval(interval);
      window.clearTimeout(timeout);
    };
  }, [indexingInProgress, refreshRepositories]);

  useEffect(() => {
    if (!pendingIndex || !['queued', 'indexing'].includes(pendingIndex.status)) return;
    let cancelled = false;
    let timer = 0;
    const deadline = pendingIndex.startedAt + INDEX_STATUS_MAX_DURATION_MS;
    const markTimedOut = () => {
      setPendingIndex((current) => current?.repository === pendingIndex.repository
        ? { ...current, status: 'timed_out' }
        : current);
    };
    const schedule = (delay: number) => {
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        markTimedOut();
        return;
      }
      timer = window.setTimeout(poll, Math.min(delay, remaining));
    };
    const poll = async () => {
      const remaining = deadline - Date.now();
      if (cancelled) return;
      if (remaining <= 0) {
        markTimedOut();
        return;
      }
      try {
        const status = await fetchIndexStatus(
          pendingIndex.repository,
          Math.min(INDEX_STATUS_REQUEST_TIMEOUT_MS, remaining),
        );
        if (cancelled) return;
        setError(null);
        if (status === 'completed') {
          setPendingIndex(null);
          await refreshRepositories();
          return;
        }
        setPendingIndex((current) => current?.repository === pendingIndex.repository
          ? { ...current, status }
          : current);
        if (status !== 'queued' && status !== 'indexing') return;
        schedule(3000);
      } catch (requestError) {
        if (cancelled) return;
        if (Date.now() >= deadline) {
          markTimedOut();
          return;
        }
        setError(describeRequestError(requestError, 'Unable to check indexing status.'));
        schedule(5000);
      }
    };
    schedule(1200);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [pendingIndex, refreshRepositories]);

  const carouselRepositories: CarouselRepository[] = useMemo(() => [
    ...publicRepositories.map((publicRepository) => ({
      repository: publicRepository.name,
      publicRepository,
      local: repositories.find((localRepository) => localRepository.repository.toLowerCase() === publicRepository.name.toLowerCase()),
    })),
    ...repositories
      .filter((localRepository) => !publicRepositories.some((publicRepository) => publicRepository.name.toLowerCase() === localRepository.repository.toLowerCase()))
      .map((local) => ({ repository: local.repository, local })),
  ], [publicRepositories, repositories]);
  const selectedRepositoryIndex = selectedRepositoryName
    ? carouselRepositories.findIndex(
        (repository) => repository.repository.toLowerCase() === selectedRepositoryName.toLowerCase(),
      )
    : -1;
  const activeCarouselPosition = selectedRepositoryIndex >= 0 ? selectedRepositoryIndex : carouselPosition;
  const centerIndex = Math.min(Math.round(activeCarouselPosition), Math.max(0, carouselRepositories.length - 1));
  const activeIndex = selectedRepositoryIndex >= 0
    ? selectedRepositoryIndex
    : selectedRepositoryName
      ? -1
      : centerIndex;
  const selectedRepository = activeIndex >= 0 ? carouselRepositories[activeIndex] : null;
  const combinedLoading = loading;

  useEffect(() => {
    if (selectedRepositoryName || !localDataAvailable) return;
    const firstQueryableIndex = carouselRepositories.findIndex((repository) => repository.local?.index_usable);
    if (firstQueryableIndex >= 0) {
      onRepositoryChange(carouselRepositories[firstQueryableIndex].repository);
    }
  }, [carouselRepositories, localDataAvailable, onRepositoryChange, selectedRepositoryName]);

  const selectCarouselPosition = (position: number) => {
    setCarouselPosition(position);
    const repository = carouselRepositories[Math.round(position)];
    onRepositoryChange(repository?.repository ?? null);
  };

  const moveSelection = (direction: -1 | 1) => {
    if (!carouselRepositories.length) return;
    const nextPosition = (Math.round(activeCarouselPosition) + direction + carouselRepositories.length) % carouselRepositories.length;
    selectCarouselPosition(nextPosition);
  };

  const handleCarouselKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      moveSelection(-1);
    }
    if (event.key === 'ArrowRight') {
      event.preventDefault();
      moveSelection(1);
    }
  };

  const handleIndexRepository = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const repoPath = path.trim();
    if (!repoPath || startingIndex) return;

    setStartingIndex(true);
    setError(null);
    setNotice(null);
    try {
      const response = await fetch(`${API_BASE_URL}/index`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ repo_path: repoPath }),
      });
      if (!response.ok) throw new Error(await readError(response));
      const body = (await response.json()) as { repositories?: string; message?: string };
      const repository = body.repositories ?? repoPath.split(/[\\/]/).filter(Boolean).at(-1) ?? 'repository';
      setPendingIndex({ repository, status: 'queued', startedAt: Date.now() });
      setNotice(body.message ?? `Indexing started for ${repository}.`);
      setPath('');
      await refreshRepositories();
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Unable to start indexing.');
    } finally {
      setStartingIndex(false);
    }
  };

  const handleUnregisterRepository = async (repository: RepositoryDetail) => {
    if (!repository.registered || deleteInProgress.current) return;
    const confirmed = window.confirm(
      `Unregister "${repository.repository}"? This removes its indexed data and registration from Bowline. The original source directory will not be deleted.`,
    );
    if (!confirmed) return;

    deleteInProgress.current = true;
    setDeletingRepository(repository.repository);
    setError(null);
    setNotice(null);
    let deletionCompleted = false;
    try {
      const response = await fetch(`${API_BASE_URL}/repositories/${encodeURIComponent(repository.repository)}`, {
        method: 'DELETE',
      });
      if (!response.ok) throw new Error(await readError(response));

      deletionCompleted = true;
      setNotice(`Repository "${repository.repository}" was unregistered. Its source directory was left untouched.`);
      const shouldReplaceSelection = selectedRepositoryRef.current?.toLowerCase() === repository.repository.toLowerCase();
      setRepositories((current) => current.filter(
        (item) => item.repository.toLowerCase() !== repository.repository.toLowerCase(),
      ));
      if (shouldReplaceSelection) {
        onRepositoryChange(null);
        setLocalDataAvailable(false);
      }
      const [, availability] = await Promise.all([
        refreshRepositories(),
        fetchRepositoryAvailability(),
      ]);

      if (shouldReplaceSelection && !selectedRepositoryRef.current) {
        const replacement = availability.find((item) => item.registered && item.index_usable);
        onRepositoryChange(replacement?.repository ?? null);
      }
    } catch (requestError) {
      const message = describeRequestError(requestError, 'Unable to unregister this repository.');
      if (deletionCompleted) {
        setNotice(`Repository "${repository.repository}" was deleted, but repository details could not be fully refreshed.`);
      }
      setError(message);
    } finally {
      deleteInProgress.current = false;
      setDeletingRepository(null);
    }
  };

  return (
    <section
      ref={sectionRef}
      className={`repo-page ${hasIntersected ? 'is-visible' : ''}`}
      id="repositories"
    >
      <main>
        <section className="repo-intro" aria-labelledby="repo-title">
          <div className="repo-title-block">
            <span className="repo-eyebrow">02 / REPOSITORIES</span>
            <h1 id="repo-title">Your<br />Repositories.</h1>
          </div>
          <p className="repo-intro-copy">
            Index your local repositories and start exploring their code with AI. Select a repository to ask questions grounded in its indexed source.
          </p>
          <p className="repo-editorial-note">
            Different codebases.<br />One intelligent interface.<br />Explore, ask, understand.
          </p>
        </section>

        <section className="repo-browser" aria-label="Your indexed repositories">
          <div className="repo-browser-heading">
            <div>
              <span className="repo-eyebrow">YOUR WORKSPACE</span>
              <p>
                {combinedLoading
                  ? 'Loading indexed repositories…'
                  : publicRepositories.length
                    ? `${publicRepositories.length} public GitHub repositories · ${repositories.filter((repository) => repository.index_usable).length} indexed locally`
                    : `${repositories.length} ${repositories.length === 1 ? 'local repository' : 'local repositories'}`}
              </p>
            </div>
            <button className="repo-refresh" type="button" onClick={() => void handleRepositoryRefresh()} disabled={refreshing}>
              <RefreshCw size={15} className={refreshing ? 'is-spinning' : ''} aria-hidden="true" />
              Refresh
            </button>
          </div>

          {error && (
            <div className="repo-alert" role="alert">
              <CircleAlert size={18} aria-hidden="true" />
              <div><strong>Local index details are unavailable.</strong><span>{error}</span></div>
              <button type="button" onClick={() => void refreshRepositories(true)}>Try again</button>
            </div>
          )}

          {githubError && (
            <div className="repo-alert repo-github-alert" role="alert">
              <GitBranch size={18} aria-hidden="true" />
              <div><strong>Public GitHub repositories are unavailable.</strong><span>{githubError}</span></div>
              <button type="button" onClick={() => { setGithubLoading(true); void refreshGitHubRepositories(); }}>Try again</button>
            </div>
          )}

          {notice && <div className="repo-notice" role="status"><Check size={16} aria-hidden="true" />{notice}</div>}

          {pendingIndex && (
            (!repositories.some((repository) => repository.repository === pendingIndex.repository)
              || ['failed', 'not_found', 'timed_out'].includes(pendingIndex.status))
          ) && (
            <div className={`repo-pending-index${pendingIndex.status === 'failed' ? ' is-failed' : ''}`} role="status">
              <span className={`repo-status ${pendingIndex.status === 'failed' ? 'tone-failed' : pendingIndex.status === 'timed_out' ? 'tone-idle' : 'tone-working'}`}><i />{pendingIndex.status === 'failed' ? 'Index failed' : pendingIndex.status === 'not_found' ? 'Status unavailable' : pendingIndex.status === 'timed_out' ? 'Still running' : 'Indexing'}</span>
              <strong>{pendingIndex.repository}</strong>
              <span>{pendingIndex.status === 'failed' ? 'The API reported an indexing failure. Retry from the folder form below.' : pendingIndex.status === 'not_found' ? 'The API no longer has a status record for this indexing request.' : pendingIndex.status === 'timed_out' ? 'Status checks stopped after 10 minutes. The indexing job may still be running; it was not cancelled. Use Refresh above to check again.' : 'Files and chunks will appear here when indexing finishes.'}</span>
            </div>
          )}

          {combinedLoading ? (
            <div className="repo-loading" role="status"><LoaderCircle size={25} /><span>Loading your repositories</span></div>
          ) : carouselRepositories.length > 0 ? (
            <>
              <div className="repo-carousel-shell">
                <button
                  className="repo-carousel-arrow"
                  type="button"
                  onClick={() => moveSelection(-1)}
                  disabled={carouselRepositories.length < 2}
                  aria-label="Previous repository"
                >
                  <ChevronLeft size={21} />
                </button>
                <div
                  className="repo-carousel-container"
                  role="region"
                  aria-roledescription="carousel"
                  aria-label="Repository carousel. Activate a card or use the arrow keys to select a repository."
                  tabIndex={0}
                  onKeyDown={handleCarouselKeyDown}
                >
                  <div className="repo-carousel">
                    {carouselRepositories.map((repository, index) => {
                      const rawOffset = index - activeCarouselPosition;
                      const offset = carouselRepositories.length > 1
                        ? ((rawOffset + carouselRepositories.length / 2) % carouselRepositories.length + carouselRepositories.length) % carouselRepositories.length - carouselRepositories.length / 2
                        : rawOffset;
                      if (Math.abs(offset) > 3) return null;
                      const active = index === activeIndex;
                      const status = getCarouselStatus(repository, localDataAvailable);
                      const localRepository = repository.local;
                      const publicRepository = repository.publicRepository;
                      const distance = Math.abs(offset);
                      const isCenter = index === centerIndex;
                      const scale = isCenter ? 1.05 : Math.max(0.72, 0.88 - distance * 0.08);
                      const transform = `translate3d(${offset * 210}px, ${distance * 18}px, ${-distance * 40}px) rotateZ(${offset * 3}deg) rotateY(${offset * -10}deg) scale(${scale})`;
                      return (
                        <button
                          key={repository.repository}
                          type="button"
                          className={`repo-card${active ? ' selected' : ''}`}
                          data-offset={offset.toFixed(2)}
                          style={{ transform, zIndex: 10 - Math.round(distance * 2), opacity: isCenter ? 1 : Math.max(0.55, 0.85 - distance * 0.15) } as CSSProperties}
                          aria-pressed={active}
                          aria-label={`${repository.repository}, ${status.label}${localRepository ? `, ${numberFormat.format(localRepository.file_count)} files, ${numberFormat.format(localRepository.chunk_count)} chunks` : publicRepository ? `, ${publicRepository.language ?? 'language not listed'}, ${publicRepository.stargazers_count} stars` : ''}`}
                          onClick={() => selectCarouselPosition(index)}
                        >
                          <div className="card-top-header">
                            <span className="card-github-icon" aria-hidden="true">
                              <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
                                <path fillRule="evenodd" clipRule="evenodd" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.53 1.032 1.53 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z" />
                              </svg>
                            </span>
                            {(publicRepository?.language || localRepository) && (
                              <span className="card-lang-badge">
                                {publicRepository?.language || 'Python'}
                              </span>
                            )}
                          </div>

                          <Repository3DArt name={repository.repository} isSelected={active} />

                          <div className="repo-card-content">
                            <span className={`repo-status tone-${status.tone}`}><i />{status.label}</span>
                            <strong>{repository.repository}</strong>
                            <div className="repo-card-meta">
                              {localRepository ? (
                                <>
                                  <span><FileCode2 size={13} aria-hidden="true" />{numberFormat.format(localRepository.file_count)} files</span>
                                  <span><Database size={13} aria-hidden="true" />{numberFormat.format(localRepository.chunk_count)} chunks</span>
                                </>
                              ) : publicRepository ? (
                                <>
                                  <span><Star size={12} aria-hidden="true" />{numberFormat.format(publicRepository.stargazers_count)}</span>
                                  <span><GitFork size={12} aria-hidden="true" />{numberFormat.format(publicRepository.forks_count)}</span>
                                </>
                              ) : null}
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
                <button
                  className="repo-carousel-arrow"
                  type="button"
                  onClick={() => moveSelection(1)}
                  disabled={carouselRepositories.length < 2}
                  aria-label="Next repository"
                >
                  <ChevronRight size={21} />
                </button>
              </div>

              <div className="repo-carousel-footer">
                <div className="repo-pagination" aria-label="Choose repository">
                  {carouselRepositories.map((repository, index) => (
                    <button
                      key={repository.repository}
                      type="button"
                      className={index === activeIndex ? 'is-active' : ''}
                      aria-label={`Show ${repository.repository}`}
                      aria-current={index === activeIndex ? 'true' : undefined}
                      onClick={() => selectCarouselPosition(index)}
                    />
                  ))}
                </div>
                <span className="repo-pointer-guide">Select a card or use the arrows</span>
                <span className="repo-touch-guide">Tap a card or use arrows to explore</span>
              </div>

              {selectedRepository && (
                <div className="repo-selected-summary">
                  <div className="repo-summary-icon"><FolderGit2 size={21} aria-hidden="true" /></div>
                  <div className="repo-summary-copy">
                    <span className="repo-eyebrow">{selectedRepository.local ? 'LOCAL INDEXED REPOSITORY' : 'PUBLIC GITHUB REPOSITORY'}</span>
                    <strong>{selectedRepository.repository}</strong>
                    <span>
                      {selectedRepository.local
                        ? `${numberFormat.format(selectedRepository.local.file_count)} indexed files · ${numberFormat.format(selectedRepository.local.chunk_count)} chunks`
                        : selectedRepository.publicRepository
                          ? `${selectedRepository.publicRepository.language ?? 'Language not listed'} · ${numberFormat.format(selectedRepository.publicRepository.stargazers_count)} stars · ${numberFormat.format(selectedRepository.publicRepository.forks_count)} forks`
                          : 'Local index data unavailable'}
                    </span>
                  </div>
                  {(() => { const status = getCarouselStatus(selectedRepository, localDataAvailable); return <span className={`repo-status tone-${status.tone}`}><i />{status.label}</span>; })()}
                  {selectedRepository.local?.index_usable ? (
                    <Link className="repo-ask-link" to={`/query?repository=${encodeURIComponent(selectedRepository.repository)}`}>
                      Ask this repository <ArrowRight size={16} aria-hidden="true" />
                    </Link>
                  ) : selectedRepository.publicRepository ? (
                    <a className="repo-ask-link" href={selectedRepository.publicRepository.html_url} target="_blank" rel="noreferrer">
                      View on GitHub <ArrowRight size={16} aria-hidden="true" />
                    </a>
                  ) : <a className="repo-ask-link" href="#add-repository">Index a local copy <ArrowRight size={16} aria-hidden="true" /></a>}
                  {selectedRepository.local?.registered && (
                    <button
                      className="repo-ask-link"
                      type="button"
                      aria-label={`Unregister ${selectedRepository.repository}`}
                      aria-busy={deletingRepository === selectedRepository.repository}
                      disabled={deletingRepository !== null}
                      style={{ border: 0, cursor: deletingRepository ? 'wait' : 'pointer', font: 'inherit' }}
                      onClick={() => void handleUnregisterRepository(selectedRepository.local!)}
                    >
                      {deletingRepository === selectedRepository.repository ? (
                        <><LoaderCircle size={15} className="is-spinning" aria-hidden="true" /> Unregistering…</>
                      ) : 'Unregister'}
                    </button>
                  )}
                </div>
              )}
            </>
          ) : githubLoading ? (
            <div className="repo-loading" role="status"><LoaderCircle size={25} /><span>Loading public GitHub repositories</span></div>
          ) : !error && !githubError ? (
            <div className="repo-empty-state">
              <div className="repo-empty-icon"><FolderGit2 size={26} aria-hidden="true" /></div>
              <h2>No repositories yet</h2>
              <p>Add a local project folder below. The API will index it and report its status here.</p>
              <a href="#add-repository">Add a repository <ArrowRight size={16} aria-hidden="true" /></a>
            </div>
          ) : null}
        </section>

        <details className="repo-add" id="add-repository">
          <summary><span><FolderGit2 size={17} aria-hidden="true" /> Add a local repository</span><ChevronRight size={17} aria-hidden="true" /></summary>
          <form onSubmit={handleIndexRepository}>
            <label htmlFor="repository-path">Folder path visible to the API server</label>
            <div className="repo-add-row">
              <input
                id="repository-path"
                name="repository-path"
                value={path}
                onChange={(event) => setPath(event.target.value)}
                placeholder={'C:\\Users\\you\\project'}
                autoComplete="off"
                required
              />
              <button type="submit" disabled={startingIndex || !path.trim()}>
                {startingIndex ? <LoaderCircle size={16} className="is-spinning" /> : <ArrowRight size={16} />}
                {startingIndex ? 'Starting…' : 'Start indexing'}
              </button>
            </div>
            <p>The path is sent only to your configured Bowline API. Indexing runs in the background; this page refreshes its status automatically.</p>
          </form>
        </details>

        <section className="repo-feature-strip" id="repository-capabilities" aria-label="Repository capabilities">
          <div className="repo-feature-item"><span><FolderGit2 size={18} /></span><h2>Local repositories</h2><p>Use folders available to your API process.</p></div>
          <div className="repo-feature-item"><span><Database size={18} /></span><h2>Automatic indexing</h2><p>AST-aware chunks with tracked progress.</p></div>
          <div className="repo-feature-item"><span><Search size={18} /></span><h2>Grounded answers</h2><p>Search code and inspect returned evidence.</p></div>
          <div className="repo-feature-item"><span><Waypoints size={18} /></span><h2>Graph-aware retrieval</h2><p>Related code can inform relevant searches.</p></div>
        </section>

        <div className="repo-bottom-note"><a href="#hero"><ArrowLeft size={14} /> Back to the hero</a><span>BOWLINE / CODEBASE INTELLIGENCE / 02</span></div>
      </main>
    </section>
  );
}

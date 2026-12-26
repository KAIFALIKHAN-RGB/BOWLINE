import { useState } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  Copy,
  FileCode2,
  GitBranch,
  LoaderCircle,
  Network,
  RotateCcw,
  Sparkles,
} from 'lucide-react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Highlight, type Language, type PrismTheme } from 'prism-react-renderer';
import {
  inspectionTargetFromSource,
  type AnswerSource,
  type InspectionTarget,
  type QuerySession,
} from '../codeIntelligenceApi';

const codeTheme: PrismTheme = {
  plain: {
    color: '#f0e8f6',
    backgroundColor: 'transparent',
  },
  styles: [
    { types: ['comment', 'prolog', 'doctype', 'cdata'], style: { color: '#9d8da9', fontStyle: 'italic' } },
    { types: ['punctuation'], style: { color: '#b6a6c2' } },
    { types: ['keyword', 'builtin', 'operator', 'selector'], style: { color: '#c9a4ff' } },
    { types: ['string', 'char', 'attr-value', 'regex'], style: { color: '#ff9daa' } },
    { types: ['number', 'boolean', 'constant'], style: { color: '#f2cd8a' } },
    { types: ['function', 'class-name'], style: { color: '#a9e6d3' } },
    { types: ['variable', 'parameter'], style: { color: '#f0e8f6' } },
  ],
};

const HIGHLIGHTABLE = new Set([
  'python',
  'bash',
  'json',
  'javascript',
  'typescript',
  'tsx',
  'jsx',
  'markup',
  'html',
  'css',
  'sql',
  'yaml',
  'diff',
  'go',
  'rust',
  'java',
]);

async function copyToClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const area = document.createElement('textarea');
      area.value = text;
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      const copied = document.execCommand('copy');
      area.remove();
      return copied;
    } catch {
      return false;
    }
  }
}

function AnswerCodeBlock({ code, language }: { code: string; language: string }) {
  const [copied, setCopied] = useState(false);
  const normalized = language.toLowerCase();
  const supported = HIGHLIGHTABLE.has(normalized);
  const label = normalized === 'text' || normalized === 'plaintext' ? 'code' : normalized;

  const handleCopy = async () => {
    if (await copyToClipboard(code)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    }
  };

  return (
    <div className="answer-code">
      <div className="answer-code-head">
        <span>{label}</span>
        <button type="button" onClick={() => void handleCopy()} aria-label="Copy code block">
          {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      {supported ? (
        <Highlight theme={codeTheme} code={code} language={normalized as Language}>
          {({ tokens, getLineProps, getTokenProps }) => (
            <pre className="answer-code-pre">
              {tokens.map((line, lineIndex) => (
                <div key={lineIndex} {...getLineProps({ line })}>
                  {line.map((token, tokenIndex) => (
                    <span key={tokenIndex} {...getTokenProps({ token })} />
                  ))}
                </div>
              ))}
            </pre>
          )}
        </Highlight>
      ) : (
        <pre className="answer-code-pre answer-code-plain">{code}</pre>
      )}
    </div>
  );
}

const markdownComponents: Components = {
  code({ className, children }) {
    const text = String(children).replace(/\n$/, '');
    const match = /language-([\w-]+)/.exec(className ?? '');
    if (!match && !text.includes('\n')) {
      return <code className="answer-inline-code">{text}</code>;
    }
    return <AnswerCodeBlock code={text} language={match?.[1] ?? 'text'} />;
  },
  pre({ children }) {
    return <>{children}</>;
  },
  a({ href, children }) {
    return (
      <a href={href} target="_blank" rel="noreferrer">
        {children}
      </a>
    );
  },
  table({ children }) {
    return (
      <div className="answer-table-wrap">
        <table>{children}</table>
      </div>
    );
  },
};

function EvidenceItem({
  source,
  index,
  repository,
  onInspect,
}: {
  source: AnswerSource;
  index: number;
  repository: string;
  onInspect: (target: InspectionTarget) => void;
}) {
  const [copied, setCopied] = useState(false);
  const target = inspectionTargetFromSource(repository, source);
  const path = source.metadata?.file_path ?? 'Source file';
  const symbol = source.metadata?.name;
  const startLine = source.metadata?.start_line;
  const endLine = source.metadata?.end_line;
  const lineLabel =
    typeof startLine === 'number'
      ? typeof endLine === 'number' && endLine !== startLine
        ? `${startLine}–${endLine}`
        : `${startLine}`
      : null;
  const similarity =
    typeof source.similarity === 'number' ? `${Math.round(source.similarity)}%` : null;

  const handleCopy = async () => {
    if (await copyToClipboard(source.code)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    }
  };

  return (
    <article className="evidence-item">
      <div className="evidence-head">
        <span className="evidence-index">{String(index + 1).padStart(2, '0')}</span>
        <div className="evidence-identity">
          <span className="evidence-repository">{source.metadata?.repository || repository}</span>
          <span className="evidence-path" title={path}>{path}</span>
          <span className="evidence-symbol">
            {symbol ?? 'Chunk'}
            {lineLabel ? ` · lines ${lineLabel}` : ''}
          </span>
        </div>
      </div>
      <pre className="evidence-code">{source.code}</pre>
      <div className="evidence-foot">
        <span>
          {source.source_origin === 'graph' ? 'Graph context' : 'Vector match'}
          {similarity ? ` · ${similarity} similarity` : ''}
        </span>
        <div className="evidence-actions">
          <button type="button" onClick={() => void handleCopy()} aria-label="Copy evidence code">
            {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
            {copied ? 'Copied' : 'Copy'}
          </button>
          <button
            type="button"
            onClick={() => target && onInspect(target)}
            disabled={!target}
            aria-label={`Inspect ${path} in the code viewer`}
          >
            Inspect <ArrowRight size={13} aria-hidden="true" />
          </button>
        </div>
      </div>
    </article>
  );
}

export default function GroundedAnswers({
  session,
  selectedRepository,
  onAskAgain,
  onRetry,
  onInspectSource,
  onExploreGraph,
  onChooseRepository,
}: {
  session: QuerySession | null;
  selectedRepository: string | null;
  onAskAgain: () => void;
  onRetry: () => void;
  onInspectSource: (target: InspectionTarget) => void;
  onExploreGraph: (filePath?: string) => void;
  onChooseRepository: (query: string, repository: string) => void;
}) {
  const [answerCopied, setAnswerCopied] = useState(false);
  const result = session?.status === 'success' ? session : null;
  const sources = result?.sources ?? [];
  const repository = result?.repository ?? result?.repositories[0] ?? selectedRepository ?? '';
  const isGeneral = result?.result_kind === 'general';
  const isGrounded = result?.result_kind === 'grounded';
  const isNoEvidence = result?.result_kind === 'no_evidence';
  const vectorCount = sources.filter((source) => source.source_origin !== 'graph').length;
  const graphCount = sources.filter((source) => source.source_origin === 'graph').length;
  const firstSourceTarget = result ? inspectionTargetFromSource(repository, sources[0] ?? { code: '' }) : null;

  const handleCopyAnswer = async () => {
    if (!result?.answer) return;
    if (await copyToClipboard(result.answer)) {
      setAnswerCopied(true);
      window.setTimeout(() => setAnswerCopied(false), 1800);
    }
  };

  const modeLabel = isGeneral
    ? 'General explanation · no repository evidence used'
    : isNoEvidence
      ? 'No sufficiently relevant code evidence was found'
      : result?.retrieval_mode === 'graph'
    ? result.retrieval_fallback
      ? 'Graph retrieval · vector fallback'
      : 'Graph retrieval'
    : result?.retrieval_mode === 'vector'
      ? 'Vector retrieval'
      : 'Retrieval mode not reported';

  return (
    <section id="answers" className="intel-layer answers-layer" aria-labelledby="answers-title">
      <header className="intel-heading">
        <span className="intel-eyebrow"><span>04</span> / GROUNDED ANSWERS</span>
        <div className="intel-heading-grid">
          <h1 id="answers-title">Shared <em>Answers.</em></h1>
          <p>
            Every claim arrives with the code that supports it. Read the answer, then follow any
            citation into the exact source file and line range.
          </p>
        </div>
      </header>

      {session?.status === 'loading' ? (
        <div className="intel-empty" role="status" aria-live="polite">
          <span className="intel-empty-mark" aria-hidden="true"><LoaderCircle size={22} className="is-spinning" /></span>
          <h2>{session.search_origin === 'universal' ? 'Finding the right context.' : 'Following the code trail.'}</h2>
          <p>{session.search_origin === 'universal' ? 'Searching usable indexed repositories for evidence.' : `Searching ${session.repository ?? 'the selected repository'} for relevant code.`}</p>
        </div>
      ) : session?.status === 'error' ? (
        <div className="intel-empty" role="alert">
          <span className="intel-empty-mark" aria-hidden="true"><Sparkles size={22} /></span>
          <h2>The query could not be completed.</h2>
          <p>{session.error}</p>
          <div className="answer-repository-choices" aria-label="Query actions">
            <button type="button" className="intel-action" onClick={onRetry}>Try again <RotateCcw size={15} aria-hidden="true" /></button>
            <button type="button" className="intel-action intel-action-quiet" onClick={onAskAgain}>Return to search <ArrowRight size={15} aria-hidden="true" /></button>
          </div>
        </div>
      ) : result?.result_kind === 'clarification' ? (
        <div className="intel-empty">
          <span className="intel-empty-mark" aria-hidden="true"><Sparkles size={22} /></span>
          <h2>Choose a repository.</h2>
          <p>{result.clarification_question ?? 'Several repositories contain relevant evidence.'}</p>
          <div className="answer-repository-choices" aria-label="Matching repositories">
            {result.repositories.map((candidate) => (
              <button type="button" className="intel-action" key={candidate} onClick={() => onChooseRepository(result.query, candidate)}>
                Search {candidate} <ArrowRight size={15} aria-hidden="true" />
              </button>
            ))}
          </div>
        </div>
      ) : !result ? (
        <div className="intel-empty">
          <span className="intel-empty-mark" aria-hidden="true"><Sparkles size={22} /></span>
          <h2>No grounded answer yet.</h2>
          <p>
            Ask a question in the previous chapter. The response, its retrieval details and its
            supporting code will appear here without another request.
          </p>
          <button type="button" className="intel-action" onClick={onAskAgain}>
            Ask a question <ArrowRight size={15} aria-hidden="true" />
          </button>
        </div>
      ) : (
        <div className="answers-grid">
          <article className="answer-document">
            <div className="answer-document-head">
              <div>
                <span className="answer-kicker">{isGeneral ? 'GENERAL EXPLANATION' : isNoEvidence ? 'NO CODE EVIDENCE' : 'GROUNDED RESPONSE'}</span>
                <h2>{isGeneral ? 'A general explanation' : isNoEvidence ? 'No relevant code found' : result.repositories.length > 1 ? 'Across repositories' : repository || 'Repository answer'}</h2>
                <p className="answer-meta-line">
                  {modeLabel}
                  {!isGeneral && !isNoEvidence && <><span aria-hidden="true">·</span>{sources.length} {sources.length === 1 ? 'source' : 'sources'}</>}
                  {typeof result.retrieval_time_ms === 'number' && (
                    <>
                      <span aria-hidden="true">·</span>
                      {Math.round(result.retrieval_time_ms)} ms retrieval
                    </>
                  )}
                </p>
              </div>
              {result.answer && <button type="button" className="intel-action intel-action-quiet" onClick={() => void handleCopyAnswer()}>
                {answerCopied ? <Check size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
                {answerCopied ? 'Copied' : 'Copy answer'}
              </button>}
            </div>

            <div className="answer-prose">
              <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
                {result.answer ?? ''}
              </ReactMarkdown>
            </div>

            {result.partial && result.failed_repositories?.length ? (
              <p className="answer-partial-note" role="status">
                Some repositories could not be searched: {result.failed_repositories.join(', ')}.
              </p>
            ) : null}

            <footer className="answer-footnote">
              <span>{isGeneral ? 'This is a general explanation; no repository sources were used.' : isNoEvidence ? 'No repository-specific claims or citations were added.' : 'Generated only from the retrieved chunks listed beside it.'}</span>
              <button type="button" onClick={onAskAgain}>
                Ask another question <ArrowUpRight size={13} aria-hidden="true" />
              </button>
            </footer>
          </article>

          {isGrounded && <aside className="answer-aside" aria-label="Retrieval details and evidence">
            <section className="insight-block">
              <div className="aside-heading">
                <span className="aside-kicker">RETRIEVAL INSIGHTS</span>
                <Network size={16} aria-hidden="true" />
              </div>
              <dl className="insight-list">
                <div><dt>Repository</dt><dd>{repository || 'Not reported'}</dd></div>
                <div><dt>Mode</dt><dd>{modeLabel}</dd></div>
                <div><dt>Retrieved chunks</dt><dd>{sources.length}</dd></div>
                <div>
                  <dt>Retrieval time</dt>
                  <dd>
                    {typeof result.retrieval_time_ms === 'number'
                      ? `${result.retrieval_time_ms.toFixed(1)} ms`
                      : 'Not reported'}
                  </dd>
                </div>
                {(vectorCount > 0 || graphCount > 0) && (
                  <div>
                    <dt>Evidence mix</dt>
                    <dd>{vectorCount} vector · {graphCount} graph</dd>
                  </div>
                )}
              </dl>
              <button
                type="button"
                className="aside-link"
                onClick={() => onExploreGraph(firstSourceTarget?.filePath)}
                disabled={!firstSourceTarget}
              >
                <GitBranch size={15} aria-hidden="true" />
                Explore the dependency graph
                <ArrowRight size={14} aria-hidden="true" />
              </button>
            </section>

            <section className="evidence-block">
              <div className="aside-heading">
                <span className="aside-kicker">EVIDENCE</span>
                <span className="aside-count">{sources.length}</span>
              </div>
              {sources.length === 0 ? (
                <p className="evidence-empty">
                  This response did not return citation records, so there is no source evidence to
                  inspect.
                </p>
              ) : (
                <div className="evidence-list">
                  {sources.map((source, index) => (
                    <EvidenceItem
                      key={`${source.metadata?.file_path ?? 'source'}-${source.metadata?.start_line ?? ''}-${index}`}
                      source={source}
                      index={index}
                      repository={repository}
                      onInspect={onInspectSource}
                    />
                  ))}
                </div>
              )}
            </section>

            <p className="aside-note">
              <FileCode2 size={13} aria-hidden="true" />
              Citations keep the file, symbol and line range returned by the retriever. Nothing is
              added when that metadata is missing.
            </p>
          </aside>}
        </div>
      )}
    </section>
  );
}

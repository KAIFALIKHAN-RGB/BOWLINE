import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Copy,
  FileCode2,
  Folder,
  FolderOpen,
  GitBranch,
  LoaderCircle,
  RefreshCw,
  Search,
} from 'lucide-react';
import { Highlight, type Language, type PrismTheme } from 'prism-react-renderer';
import {
  fetchRepositoryFile,
  fetchRepositoryFiles,
  toRepositoryRelativePath,
  type InspectionTarget,
  type RepositoryFile,
  type RepositoryGraph,
} from '../codeIntelligenceApi';

type LoadState = 'idle' | 'loading' | 'ready' | 'error';
type FilesResult =
  | { key: string; status: 'ready'; files: string[] }
  | { key: string; status: 'error'; message: string };
type FileResult =
  | { key: string; status: 'ready'; file: RepositoryFile }
  | { key: string; status: 'error'; message: string };

type FolderNode = { type: 'folder'; name: string; path: string; children: TreeNode[] };
type FileNode = { type: 'file'; name: string; path: string };
type TreeNode = FolderNode | FileNode;

const codeTheme: PrismTheme = {
  plain: { color: '#eee6f5', backgroundColor: 'transparent' },
  styles: [
    { types: ['comment', 'prolog', 'doctype', 'cdata'], style: { color: '#8f8199', fontStyle: 'italic' } },
    { types: ['punctuation'], style: { color: '#b3a4bf' } },
    { types: ['keyword', 'builtin', 'operator'], style: { color: '#c9a4ff' } },
    { types: ['string', 'char', 'regex'], style: { color: '#ff9daa' } },
    { types: ['number', 'boolean', 'constant'], style: { color: '#f2cd8a' } },
    { types: ['function', 'class-name'], style: { color: '#a9e6d3' } },
    { types: ['decorator', 'annotation'], style: { color: '#d6f52e' } },
  ],
};

const LINE_HEIGHT = 22;
const EMPTY_FILES: string[] = [];

function buildFileTree(files: string[]): TreeNode[] {
  const root: FolderNode = { type: 'folder', name: '', path: '', children: [] };

  for (const file of files) {
    const parts = file.split('/').filter(Boolean);
    let cursor = root;
    parts.forEach((part, index) => {
      const isFile = index === parts.length - 1;
      const path = parts.slice(0, index + 1).join('/');
      if (isFile) {
        cursor.children.push({ type: 'file', name: part, path });
        return;
      }
      let folder = cursor.children.find(
        (node): node is FolderNode => node.type === 'folder' && node.name === part,
      );
      if (!folder) {
        folder = { type: 'folder', name: part, path, children: [] };
        cursor.children.push(folder);
      }
      cursor = folder;
    });
  }

  const sortNodes = (nodes: TreeNode[]) => {
    nodes.sort((left, right) => {
      if (left.type !== right.type) return left.type === 'folder' ? -1 : 1;
      return left.name.localeCompare(right.name);
    });
    nodes.forEach((node) => {
      if (node.type === 'folder') sortNodes(node.children);
    });
  };
  sortNodes(root.children);
  return root.children;
}

function allFolderPaths(files: string[]): string[] {
  const folders = new Set<string>();
  for (const file of files) {
    const parts = file.split('/');
    for (let index = 1; index < parts.length; index += 1) {
      folders.add(parts.slice(0, index).join('/'));
    }
  }
  return [...folders];
}

function FileTree({
  nodes,
  activePath,
  expanded,
  forceOpen,
  onToggle,
  onSelect,
  depth = 0,
}: {
  nodes: TreeNode[];
  activePath: string | null;
  expanded: Set<string>;
  forceOpen: boolean;
  onToggle: (path: string) => void;
  onSelect: (path: string) => void;
  depth?: number;
}) {
  return (
    <ul className={`file-tree-list${depth === 0 ? ' is-root' : ''}`}>
      {nodes.map((node) => {
        if (node.type === 'folder') {
          const open = forceOpen || expanded.has(node.path);
          return (
            <li key={node.path} className="file-tree-folder">
              <button
                type="button"
                className="file-tree-row file-tree-folder-row"
                style={{ paddingLeft: `${10 + depth * 14}px` }}
                onClick={() => onToggle(node.path)}
                aria-expanded={open}
              >
                {open ? <ChevronDown size={13} aria-hidden="true" /> : <ChevronRight size={13} aria-hidden="true" />}
                {open ? <FolderOpen size={14} aria-hidden="true" /> : <Folder size={14} aria-hidden="true" />}
                <span title={node.path}>{node.name}</span>
              </button>
              {open && (
                <FileTree
                  nodes={node.children}
                  activePath={activePath}
                  expanded={expanded}
                  forceOpen={forceOpen}
                  onToggle={onToggle}
                  onSelect={onSelect}
                  depth={depth + 1}
                />
              )}
            </li>
          );
        }

        return (
          <li key={node.path}>
            <button
              type="button"
              className={`file-tree-row file-tree-file${activePath === node.path ? ' is-active' : ''}`}
              style={{ paddingLeft: `${24 + depth * 14}px` }}
              onClick={() => onSelect(node.path)}
              aria-current={activePath === node.path ? 'true' : undefined}
              title={node.path}
            >
              <FileCode2 size={14} aria-hidden="true" />
              <span>{node.name}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export default function CodeInspector({
  selectedRepository,
  target,
  graph,
  graphState,
  onTargetChange,
  onExploreGraph,
  onRetryGraph,
}: {
  selectedRepository: string | null;
  target: InspectionTarget | null;
  graph: RepositoryGraph | null;
  graphState: LoadState;
  onTargetChange: (target: InspectionTarget) => void;
  onExploreGraph: (filePath?: string) => void;
  onRetryGraph: () => void;
}) {
  const [filesRevision, setFilesRevision] = useState(0);
  const [fileRevision, setFileRevision] = useState(0);
  const [filesResult, setFilesResult] = useState<FilesResult | null>(null);
  const [fileResult, setFileResult] = useState<FileResult | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState('');
  const [copied, setCopied] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const copyTimer = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimer.current !== null) window.clearTimeout(copyTimer.current);
    };
  }, []);

  const filesKey = selectedRepository ? `${selectedRepository}:${filesRevision}` : null;
  const currentFilesResult = filesResult?.key === filesKey ? filesResult : null;
  const filesState: LoadState = !filesKey ? 'idle' : currentFilesResult ? currentFilesResult.status : 'loading';
  const files = currentFilesResult?.status === 'ready' ? currentFilesResult.files : EMPTY_FILES;
  const filesError = currentFilesResult?.status === 'error' ? currentFilesResult.message : null;

  const targetPath = target && selectedRepository && target.repository === selectedRepository
    ? toRepositoryRelativePath(target.filePath, selectedRepository)
    : null;
  const activeFilePath = targetPath ?? (filesState === 'ready' ? files[0] ?? null : null);

  const fileKey = selectedRepository && activeFilePath
    ? `${selectedRepository}:${activeFilePath}:${fileRevision}`
    : null;
  const currentFileResult = fileResult?.key === fileKey ? fileResult : null;
  const fileState: LoadState = !fileKey ? 'idle' : currentFileResult ? currentFileResult.status : 'loading';
  const file = currentFileResult?.status === 'ready' ? currentFileResult.file : null;
  const fileError = currentFileResult?.status === 'error' ? currentFileResult.message : null;

  useEffect(() => {
    if (!selectedRepository || !filesKey) return;

    const controller = new AbortController();
    const key = filesKey;
    void (async () => {
      try {
        const next = await fetchRepositoryFiles(selectedRepository, controller.signal);
        if (controller.signal.aborted) return;
        setFilesResult({ key, status: 'ready', files: next });
        setExpanded(new Set(allFolderPaths(next)));
      } catch (requestError) {
        if (controller.signal.aborted) return;
        setFilesResult({
          key,
          status: 'error',
          message: requestError instanceof Error ? requestError.message : 'Could not load repository files.',
        });
      }
    })();

    return () => controller.abort();
  }, [selectedRepository, filesKey]);

  useEffect(() => {
    if (!selectedRepository || !activeFilePath || !fileKey) return;

    const controller = new AbortController();
    const key = fileKey;
    void (async () => {
      try {
        const next = await fetchRepositoryFile(selectedRepository, activeFilePath, controller.signal);
        if (controller.signal.aborted) return;
        setFileResult({ key, status: 'ready', file: next });
      } catch (requestError) {
        if (controller.signal.aborted) return;
        setFileResult({
          key,
          status: 'error',
          message: requestError instanceof Error ? requestError.message : 'Could not read this file.',
        });
      }
    })();

    return () => controller.abort();
  }, [selectedRepository, activeFilePath, fileKey]);

  const citationMatchesFile = Boolean(
    targetPath && activeFilePath && targetPath === activeFilePath,
  );
  const highlightStart = citationMatchesFile ? target?.startLine : undefined;
  const highlightEnd = citationMatchesFile ? target?.endLine ?? target?.startLine : undefined;

  useEffect(() => {
    const container = scrollRef.current;
    if (!container || fileState !== 'ready') return;
    if (!highlightStart) {
      container.scrollTop = 0;
      return;
    }
    container.scrollTop = Math.max(0, (highlightStart - 4) * LINE_HEIGHT);
  }, [fileState, activeFilePath, highlightStart]);

  const filteredFiles = useMemo(() => {
    const query = filter.trim().toLowerCase();
    if (!query) return files;
    return files.filter((path) => path.toLowerCase().includes(query));
  }, [files, filter]);

  const tree = useMemo(() => buildFileTree(filteredFiles), [filteredFiles]);

  const outgoing = useMemo(
    () => graph?.edges.filter((edge) => edge.source === activeFilePath).map((edge) => edge.target).sort() ?? [],
    [graph, activeFilePath],
  );
  const incoming = useMemo(
    () => graph?.edges.filter((edge) => edge.target === activeFilePath).map((edge) => edge.source).sort() ?? [],
    [graph, activeFilePath],
  );

  const handleToggle = (path: string) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  const handleSelectFile = (path: string) => {
    if (!selectedRepository) return;
    onTargetChange({ repository: selectedRepository, filePath: path });
  };

  const handleCopyCode = async () => {
    if (!file) return;
    try {
      await navigator.clipboard.writeText(file.content);
      setCopied(true);
      if (copyTimer.current !== null) window.clearTimeout(copyTimer.current);
      copyTimer.current = window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  const lineCount = file?.content.split('\n').length ?? 0;
  const hasCitationDetails = citationMatchesFile && Boolean(target?.symbol);

  return (
    <section id="inspect" className="intel-layer inspect-layer" aria-labelledby="inspect-title">
      <header className="intel-heading">
        <span className="intel-eyebrow"><span>05</span> / INSPECT THE CODE</span>
        <div className="intel-heading-grid">
          <h1 id="inspect-title">Inspect the <em>Code.</em></h1>
          <p>
            Move from a claim to the implementation. Browse the indexed files, open a cited range
            and read the symbol metadata the retriever captured.
          </p>
        </div>
      </header>

      {!selectedRepository ? (
        <div className="intel-empty">
          <span className="intel-empty-mark" aria-hidden="true"><FileCode2 size={22} /></span>
          <h2>Select a repository to inspect.</h2>
          <p>The code viewer reads only files registered to an indexed repository.</p>
          <a className="intel-action" href="#repositories">
            Choose a repository <ArrowRight size={15} aria-hidden="true" />
          </a>
        </div>
      ) : (
        <div className="inspect-shell">
          <aside className="inspect-panel file-panel" aria-label="Repository files">
            <div className="panel-heading">
              <div>
                <span className="panel-kicker">FILES</span>
                <strong>{selectedRepository}</strong>
              </div>
              <button
                type="button"
                className="panel-icon-button"
                onClick={() => setFilesRevision((revision) => revision + 1)}
                aria-label="Refresh repository files"
                disabled={filesState === 'loading'}
              >
                <RefreshCw size={14} className={filesState === 'loading' ? 'is-spinning' : ''} aria-hidden="true" />
              </button>
            </div>

            <label className="file-filter">
              <Search size={14} aria-hidden="true" />
              <input
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
                placeholder="Filter files"
                aria-label="Filter repository files"
              />
            </label>

            <div className="file-tree-scroll">
              {filesState === 'loading' && (
                <div className="panel-status" role="status">
                  <LoaderCircle size={16} className="is-spinning" aria-hidden="true" />
                  Loading files
                </div>
              )}
              {filesState === 'error' && (
                <div className="panel-status is-error" role="alert">
                  <CircleAlert size={15} aria-hidden="true" />
                  <span>{filesError}</span>
                  <button type="button" onClick={() => setFilesRevision((revision) => revision + 1)}>Retry</button>
                </div>
              )}
              {filesState === 'ready' && filteredFiles.length === 0 && (
                <p className="panel-status">No files match this filter.</p>
              )}
              {filesState === 'ready' && filteredFiles.length > 0 && (
                <FileTree
                  nodes={tree}
                  activePath={activeFilePath}
                  expanded={expanded}
                  forceOpen={filter.trim().length > 0}
                  onToggle={handleToggle}
                  onSelect={handleSelectFile}
                />
              )}
            </div>
          </aside>

          <div className="inspect-panel code-panel" aria-label="Source code">
            <div className="code-toolbar">
              <div className="code-identity">
                <FileCode2 size={15} aria-hidden="true" />
                <span title={activeFilePath ?? undefined}>{activeFilePath ?? 'No file selected'}</span>
              </div>
              <div className="code-toolbar-actions">
                {file && <span className="code-line-count">{lineCount} lines</span>}
                <button
                  type="button"
                  className="panel-icon-button"
                  onClick={() => void handleCopyCode()}
                  aria-label="Copy file contents"
                  disabled={!file}
                >
                  {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
                </button>
              </div>
            </div>

            {fileState === 'loading' && (
              <div className="code-placeholder" role="status">
                <LoaderCircle size={21} className="is-spinning" aria-hidden="true" />
                Reading source
              </div>
            )}
            {fileState === 'error' && (
              <div className="code-placeholder is-error" role="alert">
                <CircleAlert size={20} aria-hidden="true" />
                <span>{fileError}</span>
                <button type="button" className="intel-action intel-action-quiet" onClick={() => setFileRevision((revision) => revision + 1)}>
                  Retry <RefreshCw size={13} aria-hidden="true" />
                </button>
              </div>
            )}
            {fileState === 'idle' && (
              <div className="code-placeholder">
                <FileCode2 size={20} aria-hidden="true" />
                Select a file to inspect its source.
              </div>
            )}
            {fileState === 'ready' && file && (
              <div className="code-scroll" ref={scrollRef}>
                <Highlight theme={codeTheme} code={file.content.replace(/\n$/, '')} language={(file.language === 'html' ? 'markup' : file.language) as Language}>
                  {({ tokens, getLineProps, getTokenProps }) => (
                    <pre className="code-pre">
                      {tokens.map((line, index) => {
                        const lineNumber = index + 1;
                        const cited = Boolean(
                          highlightStart
                          && lineNumber >= highlightStart
                          && lineNumber <= (highlightEnd ?? highlightStart),
                        );
                        return (
                          <div
                            key={lineNumber}
                            {...getLineProps({ line })}
                            data-line={lineNumber}
                            className={`code-row${cited ? ' is-cited' : ''}${cited && lineNumber === highlightStart ? ' is-cited-start' : ''}`}
                          >
                            <span className="code-line-number" aria-hidden="true">{lineNumber}</span>
                            <span className="code-line-content">
                              {line.map((token, tokenIndex) => (
                                <span key={tokenIndex} {...getTokenProps({ token })} />
                              ))}
                            </span>
                          </div>
                        );
                      })}
                    </pre>
                  )}
                </Highlight>
              </div>
            )}
          </div>

          <aside className="inspect-panel details-panel" aria-label="Code intelligence">
            <div className="panel-heading">
              <div>
                <span className="panel-kicker">CONTEXT</span>
                <strong>{hasCitationDetails ? 'Cited chunk' : 'File details'}</strong>
              </div>
              <GitBranch size={16} aria-hidden="true" />
            </div>

            <dl className="detail-list">
              <div><dt>File</dt><dd title={activeFilePath ?? undefined}>{activeFilePath ?? '—'}</dd></div>
              {typeof file?.line_count === 'number' && <div><dt>Lines</dt><dd>{file.line_count}</dd></div>}
              {hasCitationDetails && target?.symbol && (
                <>
                  <div><dt>Symbol</dt><dd>{target.symbol}</dd></div>
                  {target.symbolType && <div><dt>Type</dt><dd>{target.symbolType}</dd></div>}
                  {(target.startLine || target.endLine) && (
                    <div>
                      <dt>Chunk range</dt>
                      <dd>{target.startLine ?? '?'}–{target.endLine ?? target.startLine ?? '?'}</dd>
                    </div>
                  )}
                  {target.parentClass && target.parentClass !== 'None' && (
                    <div><dt>Parent class</dt><dd>{target.parentClass}</dd></div>
                  )}
                  {target.parameters && <div><dt>Parameters</dt><dd>{target.parameters}</dd></div>}
                  {target.returnType && target.returnType !== 'None' && (
                    <div><dt>Returns</dt><dd>{target.returnType}</dd></div>
                  )}
                  {typeof target.similarity === 'number' && (
                    <div><dt>Similarity</dt><dd>{Math.round(target.similarity)}%</dd></div>
                  )}
                  {target.sourceOrigin && (
                    <div><dt>Origin</dt><dd>{target.sourceOrigin === 'graph' ? 'Graph context' : 'Vector match'}</dd></div>
                  )}
                </>
              )}
            </dl>

            <section className="relation-block">
              <div className="relation-heading">
                <h3>Imports</h3>
                <span>{outgoing.length}</span>
              </div>
              {graphState === 'error' ? (
                <p className="relation-empty">
                  Import data unavailable. <button type="button" onClick={onRetryGraph}>Retry</button>
                </p>
              ) : outgoing.length === 0 ? (
                <p className="relation-empty">No repository-local imports.</p>
              ) : (
                <ul className="relation-list">
                  {outgoing.map((path) => (
                    <li key={path}>
                      <button type="button" onClick={() => handleSelectFile(path)} title={path}>
                        <ArrowRight size={12} aria-hidden="true" />
                        {path}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="relation-block">
              <div className="relation-heading">
                <h3>Imported by</h3>
                <span>{incoming.length}</span>
              </div>
              {graphState === 'error' ? (
                <p className="relation-empty">Import data unavailable.</p>
              ) : incoming.length === 0 ? (
                <p className="relation-empty">No repository-local dependents.</p>
              ) : (
                <ul className="relation-list">
                  {incoming.map((path) => (
                    <li key={path}>
                      <button type="button" onClick={() => handleSelectFile(path)} title={path}>
                        <ArrowRight size={12} aria-hidden="true" />
                        {path}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <button
              type="button"
              className="aside-link"
              onClick={() => onExploreGraph(activeFilePath ?? undefined)}
              disabled={!activeFilePath}
            >
              <GitBranch size={15} aria-hidden="true" />
              See this file in the graph
              <ArrowRight size={14} aria-hidden="true" />
            </button>
          </aside>
        </div>
      )}
    </section>
  );
}

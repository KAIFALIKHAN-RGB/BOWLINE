export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || (import.meta.env.DEV ? '/api' : '')
).replace(/\/+$/, '');

export type AnswerSourceMetadata = {
  repository?: string;
  file_path?: string;
  name?: string;
  type?: string;
  start_line?: number;
  end_line?: number;
  parameters?: string;
  parent_class?: string;
  return_type?: string;
};

export type AnswerSource = {
  code: string;
  metadata?: AnswerSourceMetadata;
  distance?: number;
  similarity?: number;
  ranking_score?: number;
  source_origin?: 'vector' | 'graph';
};

export type GroundedAnswer = {
  answer: string;
  sources: AnswerSource[];
  repository?: string;
  retrieval_time_ms?: number;
  retrieval_mode?: 'vector' | 'graph' | null;
  retrieval_fallback?: string | null;
};

export type QuerySearchOrigin = 'universal' | 'repository';
export type QueryResultKind = 'general' | 'grounded' | 'clarification' | 'no_evidence';
export type QuerySessionStatus = 'loading' | 'success' | 'error';

/** Immutable provenance and result snapshot for one submitted query. */
export type QuerySession = Readonly<{
  id: number;
  query: string;
  search_origin: QuerySearchOrigin;
  status: QuerySessionStatus;
  result_kind?: QueryResultKind;
  repository: string | null;
  repositories: readonly string[];
  answer: string | null;
  sources: readonly AnswerSource[];
  retrieval_mode?: 'vector' | 'graph' | null;
  retrieval_fallback?: string | null;
  retrieval_time_ms?: number;
  clarification_question?: string | null;
  partial?: boolean;
  failed_repositories?: readonly string[];
  error?: string;
}>;

export type UniversalQueryResponse = Omit<
  QuerySession,
  'id' | 'status' | 'error'
>;

export type RepositorySymbolSuggestion = {
  symbol: string;
  file_path: string;
  prompt: string;
};

export type InspectionTarget = {
  repository: string;
  filePath: string;
  startLine?: number;
  endLine?: number;
  symbol?: string;
  symbolType?: string;
  parentClass?: string | null;
  parameters?: string | null;
  returnType?: string | null;
  similarity?: number;
  rankingScore?: number;
  sourceOrigin?: 'vector' | 'graph';
};

export type RepositoryFileList = {
  repository: string;
  files: string[];
};

export type RepositoryFile = {
  repository: string;
  path: string;
  language: string;
  line_count: number;
  size_bytes: number;
  content: string;
};

export type ImportGraphEdge = {
  source: string;
  target: string;
};

export type RepositoryGraph = {
  repository: string;
  nodes: string[];
  edges: ImportGraphEdge[];
  total_nodes: number;
  truncated: boolean;
  unresolved_imports: number;
};

export type GitHubImportResponse = {
  success: boolean;
  repository: string;
  status: string;
  message: string;
  already_imported?: boolean;
  cancel_token?: string | null;
};

export type RepositoryIndexStatus = {
  repository: string;
  status: string;
  progress?: { stage: string; processed: number; total: number };
  detail?: string | null;
};

export function progressLabel(progress: RepositoryIndexStatus['progress']) {
  if (!progress) return '';
  const { stage, processed, total } = progress;
  if (stage === 'scanning') return 'Scanning files…';
  if (stage === 'parsing') return `Reading files · ${processed} / ${total}`;
  if (stage === 'embedding') return `Embedding chunks · ${processed} / ${total}`;
  if (stage === 'storing') return `Saving chunks · ${processed} / ${total}`;
  return 'Finalizing index…';
}

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (body.detail) return body.detail;
  } catch {
    // Use a status-based message when the API did not return JSON.
  }
  return `Request failed (${response.status}).`;
}

async function getJson<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as T;
}

export async function fetchRepositoryFiles(
  repository: string,
  signal: AbortSignal,
): Promise<string[]> {
  const body = await getJson<RepositoryFileList>(
    `${API_BASE_URL}/repositories/${encodeURIComponent(repository)}/files`,
    signal,
  );
  return Array.isArray(body.files) ? body.files : [];
}

export async function fetchRepositoryFile(
  repository: string,
  path: string,
  signal: AbortSignal,
): Promise<RepositoryFile> {
  const query = new URLSearchParams({ path });
  return getJson<RepositoryFile>(
    `${API_BASE_URL}/repositories/${encodeURIComponent(repository)}/file?${query.toString()}`,
    signal,
  );
}

export async function fetchRepositoryGraph(
  repository: string,
  signal: AbortSignal,
): Promise<RepositoryGraph> {
  const body = await getJson<RepositoryGraph>(
    `${API_BASE_URL}/repositories/${encodeURIComponent(repository)}/graph`,
    signal,
  );
  return {
    ...body,
    nodes: Array.isArray(body.nodes) ? body.nodes : [],
    edges: Array.isArray(body.edges) ? body.edges : [],
    truncated: Boolean(body.truncated),
    unresolved_imports: Number(body.unresolved_imports) || 0,
  };
}

export async function importGitHubRepository(
  url: string,
  signal: AbortSignal,
): Promise<GitHubImportResponse> {
  const response = await fetch(`${API_BASE_URL}/repositories/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url }),
    signal,
  });
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as GitHubImportResponse;
}

export async function stopGitHubImport(repository: string, cancelToken: string) {
  const response = await fetch(`${API_BASE_URL}/repositories/import/cancel`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ repository, cancel_token: cancelToken }),
    signal: AbortSignal.timeout(10_000),
  });
  if (!response.ok) throw new Error(await readError(response));
}

export async function fetchRepositoryIndexStatus(
  repository: string,
  signal: AbortSignal,
): Promise<RepositoryIndexStatus> {
  const response = await fetch(
    `${API_BASE_URL}/index/status/${encodeURIComponent(repository)}`,
    { signal },
  );
  if (response.status === 404) return { repository, status: 'not_found' };
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as RepositoryIndexStatus;
}

export async function fetchRepositorySuggestions(
  repository: string,
  signal: AbortSignal,
): Promise<RepositorySymbolSuggestion[]> {
  const body = await getJson<{ repository: string; suggestions: RepositorySymbolSuggestion[] }>(
    `${API_BASE_URL}/repositories/${encodeURIComponent(repository)}/suggestions`,
    signal,
  );
  return Array.isArray(body.suggestions) ? body.suggestions : [];
}

/**
 * Citations normally store repository-relative paths, but indexes created by
 * older versions can contain absolute or repository-prefixed paths. Reduce
 * those to the path shape the read-only file endpoint accepts.
 */
export function toRepositoryRelativePath(filePath: string, repository: string): string {
  let normalized = filePath.replace(/\\/g, '/').replace(/^\/+/, '');
  const marker = `/${repository}/`;
  const markerIndex = normalized.toLowerCase().lastIndexOf(marker.toLowerCase());
  if (markerIndex >= 0) {
    normalized = normalized.slice(markerIndex + marker.length);
  } else if (normalized.toLowerCase().startsWith(`${repository.toLowerCase()}/`)) {
    normalized = normalized.slice(repository.length + 1);
  }
  return normalized;
}

export function inspectionTargetFromSource(
  repository: string,
  source: AnswerSource,
): InspectionTarget | null {
  const rawPath = source.metadata?.file_path;
  if (!rawPath) return null;
  const sourceRepository = source.metadata?.repository || repository;
  return {
    repository: sourceRepository,
    filePath: toRepositoryRelativePath(rawPath, sourceRepository),
    startLine: source.metadata?.start_line,
    endLine: source.metadata?.end_line,
    symbol: source.metadata?.name,
    symbolType: source.metadata?.type,
    parentClass: source.metadata?.parent_class,
    parameters: source.metadata?.parameters,
    returnType: source.metadata?.return_type,
    similarity: source.similarity,
    rankingScore: source.ranking_score,
    sourceOrigin: source.source_origin,
  };
}

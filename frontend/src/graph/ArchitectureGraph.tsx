import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import {
  ArrowRight,
  CircleAlert,
  GitBranch,
  LoaderCircle,
  Maximize2,
  RotateCcw,
  Search,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force';
import type { ImportGraphEdge, RepositoryGraph } from '../codeIntelligenceApi';

type LoadState = 'idle' | 'loading' | 'ready' | 'error';
type Position = { x: number; y: number };
type PositionMap = Record<string, Position>;
type LayoutNode = { id: string; width: number; isTest: boolean };

type SimNode = SimulationNodeDatum & { id: string };
type SimLink = SimulationLinkDatum<SimNode> & { id: string };

const WIDTH = 1200;
const HEIGHT = 620;
const NODE_HEIGHT = 32;

function clamp(value: number, minimum: number, maximum: number) {
  return Math.min(maximum, Math.max(minimum, value));
}

function fileName(path: string) {
  return path.split('/').pop() ?? path;
}

function nodeWidth(path: string) {
  const label = fileName(path);
  return Math.round(Math.max(96, Math.min(190, label.length * 7.2 + 38)));
}

function isTestPath(path: string) {
  return (
    path.startsWith('tests/')
    || path.includes('/tests/')
    || /(^|\/)test_[^/]*\.py$/.test(path)
    || path.endsWith('_test.py')
  );
}

function computeLayout(graph: RepositoryGraph | null): {
  nodes: LayoutNode[];
  edges: ImportGraphEdge[];
  positions: PositionMap;
} {
  if (!graph || graph.nodes.length === 0) {
    return { nodes: [], edges: [], positions: {} };
  }

  const radius = Math.min(300, 100 + graph.nodes.length * 6);
  const simNodes: SimNode[] = graph.nodes.map((id, index) => {
    const angle = (index / graph.nodes.length) * Math.PI * 2;
    return {
      id,
      x: WIDTH / 2 + Math.cos(angle) * radius,
      y: HEIGHT / 2 + Math.sin(angle) * radius,
    };
  });
  const simLinks: SimLink[] = graph.edges.map((edge, index) => ({
    id: `${index}`,
    source: edge.source,
    target: edge.target,
  }));

  const simulation = forceSimulation<SimNode>(simNodes)
    .force(
      'link',
      forceLink<SimNode, SimLink>(simLinks)
        .id((node) => node.id)
        .distance(118)
        .strength(0.55),
    )
    .force('charge', forceManyBody<SimNode>().strength(-430))
    .force('center', forceCenter(WIDTH / 2, HEIGHT / 2))
    .force('collide', forceCollide<SimNode>().radius(64))
    .stop();
  simulation.tick(300);

  const positions: PositionMap = {};
  for (const node of simNodes) {
    positions[node.id] = { x: node.x ?? WIDTH / 2, y: node.y ?? HEIGHT / 2 };
  }

  return {
    nodes: graph.nodes.map((id) => ({ id, width: nodeWidth(id), isTest: isTestPath(id) })),
    edges: graph.edges,
    positions,
  };
}

function computeFit(nodes: LayoutNode[], positions: PositionMap) {
  if (nodes.length === 0) return { x: 0, y: 0, k: 1 };

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const node of nodes) {
    const position = positions[node.id];
    if (!position) continue;
    minX = Math.min(minX, position.x - node.width / 2 - 36);
    maxX = Math.max(maxX, position.x + node.width / 2 + 36);
    minY = Math.min(minY, position.y - NODE_HEIGHT - 36);
    maxY = Math.max(maxY, position.y + NODE_HEIGHT + 36);
  }

  if (!Number.isFinite(minX)) return { x: 0, y: 0, k: 1 };

  const k = clamp(
    Math.min(WIDTH / Math.max(1, maxX - minX), HEIGHT / Math.max(1, maxY - minY)) * 0.9,
    0.32,
    1.25,
  );

  return {
    k,
    x: (WIDTH - (maxX + minX) * k) / 2,
    y: (HEIGHT - (maxY + minY) * k) / 2,
  };
}

function edgePath(
  source: Position,
  target: Position,
  sourceWidth: number,
  targetWidth: number,
) {
  const dx = target.x - source.x;
  const dy = target.y - source.y;
  const distance = Math.hypot(dx, dy) || 1;
  const ux = dx / distance;
  const uy = dy / distance;
  const start = { x: source.x + ux * (sourceWidth / 2 + 4), y: source.y + uy * 4 };
  const end = { x: target.x - ux * (targetWidth / 2 + 9), y: target.y - uy * 4 };
  const middleX = (start.x + end.x) / 2;
  const middleY = (start.y + end.y) / 2;
  const curve = Math.min(46, distance * 0.14);

  return `M ${start.x} ${start.y} Q ${middleX - uy * curve} ${middleY + ux * curve} ${end.x} ${end.y}`;
}

type Interaction =
  | { mode: 'pan'; startX: number; startY: number; originX: number; originY: number }
  | { mode: 'node'; id: string; startX: number; startY: number };

export default function ArchitectureGraph({
  repository,
  graph,
  state,
  error,
  onRetry,
  onInspectFile,
  focusFile,
}: {
  repository: string | null;
  graph: RepositoryGraph | null;
  state: LoadState;
  error: string | null;
  onRetry: () => void;
  onInspectFile: (filePath: string) => void;
  focusFile: string | null;
}) {
  const layout = useMemo(() => computeLayout(graph), [graph]);
  const nodeById = useMemo(
    () => new Map(layout.nodes.map((node) => [node.id, node])),
    [layout.nodes],
  );

  const [positions, setPositions] = useState<PositionMap>(() => layout.positions);
  const [view, setView] = useState(() => computeFit(layout.nodes, layout.positions));
  const [selected, setSelected] = useState<string | null>(() => (
    focusFile && graph?.nodes.includes(focusFile) ? focusFile : null
  ));
  const [search, setSearch] = useState('');
  const [mode, setMode] = useState<'all' | 'dependencies' | 'dependents'>('all');

  const svgRef = useRef<SVGSVGElement>(null);
  const interaction = useRef<Interaction | null>(null);
  const dragged = useRef(false);
  const activePositions = useMemo(
    () => (Object.keys(positions).length > 0 ? positions : layout.positions),
    [positions, layout.positions],
  );

  useEffect(() => {
    if (!focusFile || !graph?.nodes.includes(focusFile)) return;
    const frame = window.requestAnimationFrame(() => {
      setSelected(focusFile);
      setMode('all');
    });
    return () => window.cancelAnimationFrame(frame);
  }, [focusFile, graph]);

  const outgoing = useMemo(
    () => (selected
      ? (graph?.edges.filter((edge) => edge.source === selected).map((edge) => edge.target).sort() ?? [])
      : []),
    [graph, selected],
  );
  const incoming = useMemo(
    () => (selected
      ? (graph?.edges.filter((edge) => edge.target === selected).map((edge) => edge.source).sort() ?? [])
      : []),
    [graph, selected],
  );
  const related = useMemo(
    () => new Set(selected ? [selected, ...outgoing, ...incoming] : []),
    [selected, outgoing, incoming],
  );

  const query = search.trim().toLowerCase();
  const matches = useMemo(
    () => (query
      ? new Set((graph?.nodes ?? []).filter((path) => path.toLowerCase().includes(query)))
      : null),
    [query, graph],
  );

  const svgPoint = useCallback((clientX: number, clientY: number) => {
    const svg = svgRef.current;
    if (!svg) return { x: 0, y: 0 };
    const point = svg.createSVGPoint();
    point.x = clientX;
    point.y = clientY;
    const matrix = svg.getScreenCTM();
    if (!matrix) return { x: 0, y: 0 };
    const local = point.matrixTransform(matrix.inverse());
    return { x: local.x, y: local.y };
  }, []);

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const handleWheel = (event: WheelEvent) => {
      event.preventDefault();
      const point = svgPoint(event.clientX, event.clientY);
      setView((current) => {
        const factor = Math.exp(-event.deltaY * 0.0014);
        const k = clamp(current.k * factor, 0.3, 2.6);
        return {
          k,
          x: point.x - ((point.x - current.x) / current.k) * k,
          y: point.y - ((point.y - current.y) / current.k) * k,
        };
      });
    };
    svg.addEventListener('wheel', handleWheel, { passive: false });
    return () => svg.removeEventListener('wheel', handleWheel);
  }, [svgPoint]);

  const zoomBy = (factor: number) => {
    setView((current) => {
      const k = clamp(current.k * factor, 0.3, 2.6);
      const centerX = WIDTH / 2;
      const centerY = HEIGHT / 2;
      return {
        k,
        x: centerX - ((centerX - current.x) / current.k) * k,
        y: centerY - ((centerY - current.y) / current.k) * k,
      };
    });
  };

  const fit = () => setView(computeFit(layout.nodes, activePositions));

  const reset = () => {
    setPositions(layout.positions);
    setSelected(null);
    setMode('all');
    setSearch('');
    setView(computeFit(layout.nodes, layout.positions));
  };

  const handleBackgroundPointerDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (event.button !== 0) return;
    const point = svgPoint(event.clientX, event.clientY);
    interaction.current = {
      mode: 'pan',
      startX: point.x,
      startY: point.y,
      originX: view.x,
      originY: view.y,
    };
    dragged.current = false;
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const handleNodePointerDown = (event: ReactPointerEvent<SVGGElement>, id: string) => {
    event.stopPropagation();
    if (event.button !== 0) return;
    const point = svgPoint(event.clientX, event.clientY);
    interaction.current = { mode: 'node', id, startX: point.x, startY: point.y };
    dragged.current = false;
    svgRef.current?.setPointerCapture(event.pointerId);
  };

  const handlePointerMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    const active = interaction.current;
    if (!active) return;
    const point = svgPoint(event.clientX, event.clientY);

    if (active.mode === 'pan') {
      if (Math.hypot(point.x - active.startX, point.y - active.startY) > 3) dragged.current = true;
      setView((current) => ({
        ...current,
        x: active.originX + (point.x - active.startX),
        y: active.originY + (point.y - active.startY),
      }));
      return;
    }

    if (!dragged.current && Math.hypot(point.x - active.startX, point.y - active.startY) <= 3) return;
    dragged.current = true;
    const graphX = (point.x - view.x) / view.k;
    const graphY = (point.y - view.y) / view.k;
    setPositions((current) => ({
      ...current,
      [active.id]: { x: graphX, y: graphY },
    }));
  };

  const handlePointerUp = (event: ReactPointerEvent<SVGSVGElement>) => {
    const active = interaction.current;
    interaction.current = null;
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      // Pointer capture is already released for synthetic pointer events.
    }
    if (active?.mode === 'node' && !dragged.current) {
      setSelected(active.id);
      setMode('all');
    }
  };

  const handleNodeClick = (id: string) => {
    if (dragged.current) {
      dragged.current = false;
      return;
    }
    setSelected(id);
    setMode('all');
  };

  const selectedNode = selected ? nodeById.get(selected) : undefined;
  const selectedPosition = selected ? activePositions[selected] : undefined;
  const graphStats = {
    nodes: graph?.nodes.length ?? 0,
    edges: graph?.edges.length ?? 0,
    unresolved: graph?.unresolved_imports ?? 0,
  };

  return (
    <section id="graph" className="intel-layer graph-layer" aria-labelledby="graph-title">
      <header className="intel-heading">
        <span className="intel-eyebrow"><span>06</span> / SEE THE BIGGER PICTURE</span>
        <div className="intel-heading-grid">
          <h1 id="graph-title">See the Bigger <em>Picture.</em></h1>
          <p>
            Follow repository-local imports across files. This is the file-level graph the indexer
            can establish, not a symbol or call graph.
          </p>
        </div>
      </header>

      {!repository ? (
        <div className="intel-empty">
          <span className="intel-empty-mark" aria-hidden="true"><GitBranch size={22} /></span>
          <h2>Choose a repository to map.</h2>
          <p>The dependency graph is built from the registered source root of one indexed repository.</p>
          <a className="intel-action" href="#repositories">
            Choose a repository <ArrowRight size={15} aria-hidden="true" />
          </a>
        </div>
      ) : (
        <div className="graph-shell">
          <div className="graph-toolbar">
            <div className="graph-stats">
              <span><strong>{graphStats.nodes}</strong> files</span>
              <span><strong>{graphStats.edges}</strong> import links</span>
              <span><strong>{graphStats.unresolved}</strong> unresolved imports</span>
              {graph?.truncated && (
                <span>Showing first {graphStats.nodes} of {graph.total_nodes} files</span>
              )}
            </div>
            <label className="graph-search">
              <Search size={14} aria-hidden="true" />
              <input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key !== 'Enter' || !matches) return;
                  const first = [...matches][0];
                  if (first) setSelected(first);
                }}
                placeholder="Find a file"
                aria-label="Find a file in the dependency graph"
              />
            </label>
          </div>

          <div className="graph-main">
            <div className="graph-stage">
              {state === 'loading' && (
                <div className="graph-stage-status" role="status">
                  <LoaderCircle size={22} className="is-spinning" aria-hidden="true" />
                  Building the import graph
                </div>
              )}
              {state === 'error' && (
                <div className="graph-stage-status" role="alert">
                  <CircleAlert size={22} aria-hidden="true" />
                  <span>{error ?? 'The dependency graph could not be loaded.'}</span>
                  <button type="button" className="intel-action intel-action-quiet" onClick={onRetry}>
                    Retry <RotateCcw size={13} aria-hidden="true" />
                  </button>
                </div>
              )}
              {state === 'ready' && graphStats.nodes === 0 && (
                <div className="graph-stage-status">
                  <GitBranch size={22} aria-hidden="true" />
                  No Python files were found for this repository's import graph.
                </div>
              )}
              {state !== 'loading' && state !== 'error' && graphStats.nodes > 0 && (
                <>
                  <svg
                    ref={svgRef}
                    viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
                    role="img"
                    aria-label={`Import graph for ${repository}: ${graphStats.nodes} files and ${graphStats.edges} import links`}
                    onPointerDown={handleBackgroundPointerDown}
                    onPointerMove={handlePointerMove}
                    onPointerUp={handlePointerUp}
                    onPointerCancel={handlePointerUp}
                  >
                    <defs>
                      <marker
                        id="graph-arrow"
                        viewBox="0 0 10 10"
                        refX="9"
                        refY="5"
                        markerWidth="6"
                        markerHeight="6"
                        orient="auto-start-reverse"
                      >
                        <path d="M 0 0 L 10 5 L 0 10 z" fill="#9b86ad" />
                      </marker>
                    </defs>
                    <rect
                      x="-2000"
                      y="-2000"
                      width={WIDTH + 4000}
                      height={HEIGHT + 4000}
                      fill="transparent"
                      onClick={() => {
                        if (!dragged.current) setSelected(null);
                      }}
                    />
                    <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
                      {layout.edges.map((edge, index) => {
                        const source = activePositions[edge.source];
                        const target = activePositions[edge.target];
                        const sourceNode = nodeById.get(edge.source);
                        const targetNode = nodeById.get(edge.target);
                        if (!source || !target || !sourceNode || !targetNode) return null;

                        const outgoingEdge = selected === edge.source;
                        const incomingEdge = selected === edge.target;
                        const mutedBySelection = Boolean(selected) && !outgoingEdge && !incomingEdge;
                        const mutedByMode = Boolean(
                          selected
                          && ((mode === 'dependencies' && !outgoingEdge)
                            || (mode === 'dependents' && !incomingEdge)),
                        );

                        return (
                          <path
                            key={`${edge.source}-${edge.target}-${index}`}
                            d={edgePath(source, target, sourceNode.width, targetNode.width)}
                            className={[
                              'graph-edge',
                              outgoingEdge ? 'is-outgoing' : '',
                              incomingEdge ? 'is-incoming' : '',
                              mutedBySelection || mutedByMode ? 'is-muted' : '',
                            ].filter(Boolean).join(' ')}
                            markerEnd="url(#graph-arrow)"
                          />
                        );
                      })}

                      {layout.nodes.map((node) => {
                        const position = activePositions[node.id];
                        if (!position) return null;

                        const isSelected = selected === node.id;
                        const isRelated = related.has(node.id);
                        const dimmedBySelection = Boolean(selected) && !isRelated;
                        const dimmedByMode = Boolean(
                          selected
                          && ((mode === 'dependencies' && !isSelected && !outgoing.includes(node.id))
                            || (mode === 'dependents' && !isSelected && !incoming.includes(node.id))),
                        );

                        return (
                          <g
                            key={node.id}
                            transform={`translate(${position.x} ${position.y})`}
                            className={[
                              'graph-node',
                              node.isTest ? 'is-test' : '',
                              isSelected ? 'is-selected' : '',
                              dimmedBySelection || dimmedByMode ? 'is-dimmed' : '',
                              matches ? (matches.has(node.id) ? 'is-match' : 'is-unmatched') : '',
                            ].filter(Boolean).join(' ')}
                            role="button"
                            tabIndex={0}
                            aria-label={`${node.id}, ${outgoing.includes(node.id) ? 'dependency' : ''}${incoming.includes(node.id) ? ' dependent' : ''}`.trim()}
                            aria-pressed={isSelected}
                            onPointerDown={(event) => handleNodePointerDown(event, node.id)}
                            onClick={() => handleNodeClick(node.id)}
                            onKeyDown={(event) => {
                              if (event.key === 'Enter' || event.key === ' ') {
                                event.preventDefault();
                                setSelected(node.id);
                                setMode('all');
                              }
                            }}
                          >
                            <rect
                              x={-node.width / 2}
                              y={-NODE_HEIGHT / 2}
                              width={node.width}
                              height={NODE_HEIGHT}
                              rx={10}
                            />
                            <text textAnchor="middle" dominantBaseline="middle">
                              {fileName(node.id).length > 24
                                ? `${fileName(node.id).slice(0, 22)}…`
                                : fileName(node.id)}
                            </text>
                          </g>
                        );
                      })}
                    </g>
                  </svg>

                  <div className="graph-controls">
                    <button type="button" onClick={() => zoomBy(1.2)} aria-label="Zoom in">
                      <ZoomIn size={15} aria-hidden="true" />
                    </button>
                    <button type="button" onClick={() => zoomBy(0.83)} aria-label="Zoom out">
                      <ZoomOut size={15} aria-hidden="true" />
                    </button>
                    <button type="button" onClick={fit} aria-label="Fit graph to view">
                      <Maximize2 size={14} aria-hidden="true" />
                    </button>
                    <button type="button" onClick={reset} aria-label="Reset graph view">
                      <RotateCcw size={14} aria-hidden="true" />
                    </button>
                  </div>

                  <div className="graph-legend" aria-hidden="true">
                    <span><i className="legend-selected" /> Selected</span>
                    <span><i /> Module</span>
                    <span><i className="legend-test" /> Test file</span>
                    <span><i className="legend-edge" /> Imports</span>
                  </div>
                </>
              )}
            </div>

            <aside className="graph-sidebar">
              <div className="graph-details">
                <span className="panel-kicker">NODE DETAILS</span>
                {selected && selectedNode && selectedPosition ? (
                  <>
                    <h2>{fileName(selected)}</h2>
                    <span className="detail-path">{selected}</span>
                    <div className="graph-detail-counts">
                      <div>
                        <strong>{outgoing.length}</strong>
                        <span>Dependencies</span>
                      </div>
                      <div>
                        <strong>{incoming.length}</strong>
                        <span>Imported by</span>
                      </div>
                    </div>

                    <div className="graph-mode-switch" aria-label="Relationship highlight">
                      <button
                        type="button"
                        className={mode === 'all' ? 'is-selected' : ''}
                        aria-pressed={mode === 'all'}
                        onClick={() => setMode('all')}
                      >
                        All
                      </button>
                      <button
                        type="button"
                        className={mode === 'dependencies' ? 'is-selected' : ''}
                        aria-pressed={mode === 'dependencies'}
                        onClick={() => setMode('dependencies')}
                      >
                        Dependencies
                      </button>
                      <button
                        type="button"
                        className={mode === 'dependents' ? 'is-selected' : ''}
                        aria-pressed={mode === 'dependents'}
                        onClick={() => setMode('dependents')}
                      >
                        Dependents
                      </button>
                    </div>

                    <section className="relation-block">
                      <div className="relation-heading">
                        <h3>Imports</h3>
                        <span>{outgoing.length}</span>
                      </div>
                      {outgoing.length === 0 ? (
                        <p className="relation-empty">No repository-local imports.</p>
                      ) : (
                        <ul className="relation-list">
                          {outgoing.map((path) => (
                            <li key={path}>
                              <button type="button" onClick={() => setSelected(path)} title={path}>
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
                      {incoming.length === 0 ? (
                        <p className="relation-empty">No repository-local dependents.</p>
                      ) : (
                        <ul className="relation-list">
                          {incoming.map((path) => (
                            <li key={path}>
                              <button type="button" onClick={() => setSelected(path)} title={path}>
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
                      className="intel-action"
                      onClick={() => onInspectFile(selected)}
                    >
                      Inspect this file <ArrowRight size={14} aria-hidden="true" />
                    </button>
                  </>
                ) : (
                  <p className="graph-node-empty">
                    Select a file node to see its imports and dependents. Drag nodes to arrange the
                    graph, drag the canvas to pan, and scroll to zoom.
                  </p>
                )}
              </div>

              <div className="graph-legend-panel">
                <span className="panel-kicker">HOW TO READ THIS</span>
                <p>
                  Each node is one indexed Python file. An arrow points from a file to a file it
                  imports. Only imports that resolve inside this repository are drawn.
                </p>
                {graphStats.edges === 0 && state === 'ready' && graphStats.nodes > 0 && (
                  <p className="relation-empty">
                    No repository-local imports were found, so the graph contains files but no edges.
                  </p>
                )}
              </div>
            </aside>
          </div>
        </div>
      )}
    </section>
  );
}

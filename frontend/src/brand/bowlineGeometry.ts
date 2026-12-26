/**
 * Master geometry for the Bowline mark.
 *
 * Three rounded loops are rotated around a shared centre. Each pair of loops
 * crosses twice; the crossings are masked independently so every under-strand
 * ends beneath an over-strand instead of showing a cut ribbon tip.
 *
 * The over-under sequence alternates around every loop:
 *   coral over plum, lavender over coral, plum over lavender.
 *
 * Keep the static SVGs in public/brand/ in sync with these paths.
 */
export const BOWLINE_VIEWBOX = 120;

export type BowlineLoopId = 'coral' | 'lavender' | 'plum';

export type BowlineLoop = {
  id: BowlineLoopId;
  path: string;
};

export type BowlineCrossing = {
  id: string;
  point: { x: number; y: number };
  /** Tangent of the over-strand, in degrees. */
  angle: number;
  over: BowlineLoopId;
  under: BowlineLoopId;
};

export const BOWLINE_LOOPS: BowlineLoop[] = [
  {
    id: 'coral',
    path: 'M84 46 C84 67.54 73.25 85 60 85 C46.75 85 36 67.54 36 46 C36 24.46 46.75 7 60 7 C73.25 7 84 24.46 84 46Z',
  },
  {
    id: 'lavender',
    path: 'M96 102.91 C84.04 109.81 65.84 100.68 55.35 82.5 C44.86 64.32 46.04 43.99 58 37.09 C69.96 30.19 88.16 39.32 98.65 57.5 C109.14 75.68 107.96 96.01 96 102.91Z',
  },
  {
    id: 'plum',
    path: 'M62 37.09 C73.96 43.99 75.14 64.32 64.65 82.5 C54.16 100.68 35.96 109.81 24 102.91 C12.04 96.01 10.86 75.68 21.35 57.5 C31.84 39.32 50.04 30.19 62 37.09Z',
  },
];

/**
 * Six local crossings, ordered as they appear around the knot. Each mask band
 * follows the over-strand tangent and is only slightly wider than the ribbon,
 * so the under-strand disappears beneath the over-strand rather than ending in
 * a visible gap.
 */
export const BOWLINE_MASK_WIDTH = 15.2;

export const BOWLINE_CROSSINGS: BowlineCrossing[] = [
  { id: 'A', point: { x: 63.4, y: 84.6 }, angle: 167.0, over: 'coral', under: 'plum' },
  { id: 'B', point: { x: 56.6, y: 84.6 }, angle: -122.5, over: 'lavender', under: 'coral' },
  { id: 'C', point: { x: 60.0, y: 89.4 }, angle: 128.3, over: 'plum', under: 'lavender' },
  { id: 'D', point: { x: 36.2, y: 40.9 }, angle: -85.3, over: 'coral', under: 'plum' },
  { id: 'E', point: { x: 60.0, y: 36.1 }, angle: 22.3, over: 'plum', under: 'lavender' },
  { id: 'F', point: { x: 83.8, y: 40.9 }, angle: 35.2, over: 'lavender', under: 'coral' },
];

export const BOWLINE_COLORS = {
  plum: '#21152B',
  lavender: '#A783EF',
  coral: '#EF4438',
  chartreuse: '#C8FA32',
  ivory: '#F8F1F5',
} as const;

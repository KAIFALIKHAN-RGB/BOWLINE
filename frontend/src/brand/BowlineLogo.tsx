import { useEffect, useState } from 'react';

export type BowlineVariant = 'primary' | 'monochrome' | 'reversed' | 'small' | 'hero';

type BowlineMarkProps = {
  size?: number;
  variant?: BowlineVariant;
  animated?: boolean;
  cropToArtwork?: boolean;
  title?: string;
  className?: string;
};

const SYMBOLS: Record<BowlineVariant, string> = {
  primary: 'f',
  monochrome: 'n',
  reversed: 'n',
  small: 'f',
  hero: 'c',
};

const SYMBOLS_URL = '/brand/bowline-symbols.svg';

/** All application marks reference the exact paths and masks supplied in logo-sheet.svg. */
export function BowlineMark({
  size = 44,
  variant = 'primary',
  animated = false,
  cropToArtwork = false,
  title,
  className = '',
}: BowlineMarkProps) {
  const color = variant === 'monochrome'
    ? '#1B1226'
    : variant === 'reversed'
      ? '#F9F3EA'
      : undefined;

  return (
    <svg
      className={`bowline-mark bowline-mark-${variant}${animated ? ' is-animated' : ''}${className ? ` ${className}` : ''}`}
      width={size}
      height={size}
      viewBox={cropToArtwork ? '120 120 360 360' : '0 0 600 600'}
      fill="none"
      role={title ? 'img' : undefined}
      aria-hidden={title ? undefined : true}
      aria-label={title}
      focusable="false"
      style={color ? { color } : undefined}
    >
      {title && <title>{title}</title>}
      <use href={`${SYMBOLS_URL}#${SYMBOLS[variant]}`} x="0" y="0" width="600" height="600" />
    </svg>
  );
}

type BowlineLockupProps = {
  size?: number;
  variant?: BowlineVariant;
  tagline?: boolean;
  className?: string;
};

export function BowlineLockup({
  size = 38,
  variant = 'primary',
  tagline = false,
  className = '',
}: BowlineLockupProps) {
  return (
    <span className={`bowline-lockup${variant === 'reversed' ? ' is-reversed' : ''}${className ? ` ${className}` : ''}`}>
      <BowlineMark size={size} variant={variant} cropToArtwork />
      <span className="bowline-lockup-copy">
        <span className="bowline-wordmark">BOWLINE</span>
        {tagline && <span className="bowline-tagline">Understand how your code connects.</span>}
      </span>
    </span>
  );
}

const FORMATION_DURATION_MS = 2000;
const BOOT_STARTED_AT = typeof performance === 'undefined' ? 0 : performance.now();

/** Plays once per page load and stays complete until the app's first render is ready. */
export function BowlineBoot({ ready }: { ready: boolean }) {
  const [phase, setPhase] = useState<'forming' | 'leaving' | 'done'>('forming');
  const [reducedMotion] = useState(() =>
    typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  );
  const [animationComplete, setAnimationComplete] = useState(reducedMotion);

  useEffect(() => {
    if (reducedMotion) return;

    const elapsed = performance.now() - BOOT_STARTED_AT;
    const finish = window.setTimeout(
      () => setAnimationComplete(true),
      Math.max(0, FORMATION_DURATION_MS - elapsed),
    );
    return () => window.clearTimeout(finish);
  }, [reducedMotion]);

  useEffect(() => {
    if (!ready || !animationComplete) return;

    const leave = window.setTimeout(() => setPhase('leaving'), reducedMotion ? 0 : 200);
    const finish = window.setTimeout(() => setPhase('done'), reducedMotion ? 180 : 480);
    return () => {
      window.clearTimeout(leave);
      window.clearTimeout(finish);
    };
  }, [animationComplete, ready, reducedMotion]);

  if (phase === 'done') return null;

  return (
    <div
      className={`bowline-boot${phase === 'leaving' ? ' is-leaving' : ''}`}
      role="status"
      aria-live="polite"
      aria-label="Bowline is loading"
    >
      <div className="bowline-boot-inner">
        <img className="bowline-boot-mark" src="/brand/bowline-formation.svg" alt="" draggable="false" />
        <span className="bowline-boot-wordmark">BOWLINE</span>
        <span className="bowline-boot-tagline">Understand how your code connects.</span>
      </div>
    </div>
  );
}

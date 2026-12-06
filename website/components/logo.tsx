export function Logo() {
  return (
    <span className="inline-flex items-center gap-2 font-mono text-[15px] font-medium tracking-tight">
      <svg viewBox="0 0 16 16" className="size-4 text-brand" aria-hidden>
        <path d="M5 2H2v12h3M11 2h3v12h-3" fill="none" stroke="currentColor" strokeWidth="1.6" />
        <circle cx="8" cy="8" r="1.6" fill="currentColor" />
      </svg>
      bsonix
    </span>
  );
}

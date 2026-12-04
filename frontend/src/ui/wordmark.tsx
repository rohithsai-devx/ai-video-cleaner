export function Wordmark() {
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap text-[15px] font-semibold tracking-tight text-ink">
      <svg
        width="20"
        height="20"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.4"
        strokeLinecap="round"
        className="text-link"
        aria-hidden="true"
      >
        <path d="M6 4v16M12 8v8M18 6v12" />
      </svg>
      Stepwise
    </span>
  );
}

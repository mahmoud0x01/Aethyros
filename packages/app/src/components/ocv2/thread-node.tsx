export function ThreadNode(props: { kind: "user" | "work" | "assistant" | "live" }) {
  return (
    <div class={`n ${props.kind}`} aria-hidden="true">
      {props.kind === "live" ? (
        <i />
      ) : (
        <svg viewBox="0 0 24 24">
          {props.kind === "user" ? (
            <path d="m5 12 7-7 7 7M12 19V5" />
          ) : props.kind === "assistant" ? (
            <path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z" />
          ) : (
            <>
              <path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h12M20 18h0" />
              <circle cx="16" cy="6" r="2" />
              <circle cx="8" cy="12" r="2" />
              <circle cx="18" cy="18" r="2" />
            </>
          )}
        </svg>
      )}
    </div>
  )
}

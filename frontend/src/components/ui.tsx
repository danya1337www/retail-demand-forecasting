

import { useEffect, useRef, type ReactNode } from "react";

export type IconName =
  | "check"
  | "close"
  | "minus"
  | "plus"
  | "search"
  | "calendar"
  | "pin"
  | "arrow"
  | "help"
  | "download"
  | "info"
  | "save"
  | "comment"
  | "refresh"
  | "return"
  | "chevron";

const PATHS: Record<IconName, ReactNode> = {
  check: <path d="m5 12 4 4L19 6" />,
  close: <path d="m6 6 12 12M18 6 6 18" />,
  minus: <path d="M5 12h14" />,
  plus: <path d="M5 12h14M12 5v14" />,
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="m16 16 5 5" />
    </>
  ),
  calendar: (
    <>
      <rect x="3" y="5" width="18" height="16" rx="2" />
      <path d="M8 3v4M16 3v4M3 10h18" />
    </>
  ),
  pin: (
    <>
      <path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Z" />
      <circle cx="12" cy="10" r="2.5" />
    </>
  ),
  arrow: <path d="M5 12h14M14 7l5 5-5 5" />,
  help: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9a2.6 2.6 0 1 1 3.4 2.5c-.9.4-.9 1-.9 2M12 17h.01" />
    </>
  ),
  download: <path d="M12 3v12M7 10l5 5 5-5M4 20h16" />,
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v6M12 7h.01" />
    </>
  ),
  save: (
    <>
      <path d="M5 3h12l3 3v15H4V4a1 1 0 0 1 1-1Z" />
      <path d="M8 3v6h8V3M8 21v-7h8v7" />
    </>
  ),
  comment: <path d="M20 15a3 3 0 0 1-3 3H9l-5 3v-6a3 3 0 0 1-1-2V7a3 3 0 0 1 3-3h11a3 3 0 0 1 3 3Z" />,
  refresh: <path d="M4 4v6h6M5.5 15a7 7 0 1 0 .5-7l-2 2" />,
  return: <path d="m9 7-5 5 5 5M4 12h10a6 6 0 0 1 6 6v1" />,
  chevron: <path d="m9 6 6 6-6 6" />,
};

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg
      className="shrink-0"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}

type ButtonVariant = "primary" | "secondary" | "ghost" | "icon";

const BUTTON_STYLES: Record<ButtonVariant, string> = {
  primary:
    "h-9 px-3 gap-2 rounded-lg bg-accent text-white text-secondary font-semibold hover:bg-accent/90 disabled:bg-raised disabled:text-ink-muted disabled:border disabled:border-line aria-disabled:bg-raised aria-disabled:text-ink-muted aria-disabled:border aria-disabled:border-line aria-disabled:hover:bg-raised",
  secondary:
    "h-8 px-2.5 gap-1.5 rounded-lg border border-line-strong bg-surface text-secondary text-ink-secondary hover:bg-raised disabled:text-ink-muted disabled:bg-surface",
  ghost: "h-8 px-2 gap-1.5 rounded-lg text-secondary text-ink-secondary hover:bg-raised",
  icon: "h-8 w-8 shrink-0 justify-center rounded-lg border border-line-strong bg-surface text-ink-muted hover:bg-raised hover:text-ink disabled:text-ink-muted/50",
};

export function Button({
  variant = "secondary",
  className = "",
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant }) {
  return (
    <button
      type="button"
      className={`inline-flex shrink-0 items-center whitespace-nowrap transition-colors duration-[120ms] ease-standard disabled:cursor-not-allowed aria-disabled:cursor-not-allowed ${BUTTON_STYLES[variant]} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}

export function Spinner({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center gap-2 text-secondary text-ink-muted" role="status">
      <span
        className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-line-strong border-t-ink-muted"
        aria-hidden="true"
      />
      {label}
    </span>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-start gap-2 rounded-xl border border-line bg-surface px-6 py-8">
      <h3 className="text-body font-semibold">{title}</h3>
      <p className="max-w-[52ch] text-secondary text-ink-secondary">{description}</p>
      {action}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex flex-col items-start gap-3 rounded-xl border border-line bg-surface px-6 py-8" role="alert">
      <h3 className="text-body font-semibold">Не удалось загрузить данные</h3>
      <p className="max-w-[52ch] text-secondary text-ink-secondary">{message}</p>
      <Button onClick={onRetry}>
        <Icon name="refresh" />
        Повторить
      </Button>
    </div>
  );
}

export function Toast({
  message,
  isError,
  onClose,
}: {
  message: string;
  isError: boolean;
  onClose: () => void;
}) {
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => {
    timer.current = window.setTimeout(onClose, isError ? 9000 : 5600);
    return () => window.clearTimeout(timer.current);
  }, [message, isError, onClose]);

  return (
    <div
      role={isError ? "alert" : "status"}
      aria-live={isError ? "assertive" : "polite"}
      className={`fixed bottom-20 left-1/2 z-40 flex max-w-[min(92vw,560px)] -translate-x-1/2 items-start gap-2 rounded-xl border bg-surface px-4 py-3 text-secondary shadow-[0_8px_24px_rgba(29,30,32,0.10)] lg:bottom-6 ${
        isError ? "border-danger/40" : "border-line-strong"
      }`}
    >
      <span className={isError ? "mt-0.5 text-danger" : "mt-0.5 text-accent"}>
        <Icon name={isError ? "info" : "check"} />
      </span>
      <p className="flex-1 text-ink">{message}</p>
      <button
        type="button"
        onClick={onClose}
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-ink-muted transition-colors duration-[120ms] ease-standard hover:bg-raised hover:text-ink"
        aria-label="Закрыть уведомление"
      >
        <Icon name="close" />
      </button>
    </div>
  );
}

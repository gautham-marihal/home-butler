import type { ReactNode } from "react";

// Small line icons used across the page (all decorative: the button or text next to
// them carries the words)

type IconProps = { className?: string };

function Svg({ className = "size-4", children, width = 2.4 }: IconProps & { children: ReactNode; width?: number }) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={width}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export function PlusIcon({ className = "size-3.5" }: IconProps) {
  return (
    <Svg className={className} width={2.6}>
      <path d="M12 5v14M5 12h14" />
    </Svg>
  );
}

export function CheckIcon({ className = "size-3.5" }: IconProps) {
  return (
    <Svg className={className} width={3}>
      <path d="M5 12l5 5 9-10" />
    </Svg>
  );
}

export function CloseIcon({ className = "size-5" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <path d="M6 6l12 12M18 6L6 18" />
    </Svg>
  );
}

export function ArrowDownIcon({ className = "size-4" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <path d="M12 5v14M6 13l6 6 6-6" />
    </Svg>
  );
}

export function ArrowUpRightIcon({ className = "size-3.5" }: IconProps) {
  return (
    <Svg className={className} width={2.2}>
      <path d="M7 17L17 7M8 7h9v9" />
    </Svg>
  );
}

export function SendIcon({ className = "size-5" }: IconProps) {
  return (
    <Svg className={className} width={2.2}>
      <path d="M12 19V5M5 12l7-7 7 7" />
    </Svg>
  );
}

export function PlayIcon({ className = "size-3.5" }: IconProps) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="currentColor" aria-hidden="true">
      <path d="M8 5.5v13a1 1 0 0 0 1.5.86l11-6.5a1 1 0 0 0 0-1.72l-11-6.5A1 1 0 0 0 8 5.5Z" />
    </svg>
  );
}

export function AlertIcon({ className = "size-3.5" }: IconProps) {
  return (
    <Svg className={className} width={2.2}>
      <path d="M12 3.5 2.5 20h19L12 3.5Z" />
      <path d="M12 10v4.5M12 17.5v.01" />
    </Svg>
  );
}

export function BagIcon({ className = "size-5" }: IconProps) {
  return (
    <Svg className={className} width={1.9}>
      <path d="M5 8h14l-1 12H6L5 8Z" />
      <path d="M9 8V6.5a3 3 0 0 1 6 0V8" />
    </Svg>
  );
}

export function SunIcon({ className = "size-[18px]" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" />
    </Svg>
  );
}

export function MoonIcon({ className = "size-[18px]" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z" />
    </Svg>
  );
}

export function LogOutIcon({ className = "size-[18px]" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4" />
      <path d="M10 16l-4-4 4-4M6 12h10" />
    </Svg>
  );
}

export function ChevronDownIcon({ className = "size-4" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <path d="m6 9 6 6 6-6" />
    </Svg>
  );
}

export function MinusIcon({ className = "size-3.5" }: IconProps) {
  return (
    <Svg className={className} width={2.6}>
      <path d="M5 12h14" />
    </Svg>
  );
}

export function TrashIcon({ className = "size-3.5" }: IconProps) {
  return (
    <Svg className={className} width={2.2}>
      <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
    </Svg>
  );
}

export function CartIcon({ className = "size-5" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <path d="M3 4h2l2.4 10.2a1.5 1.5 0 0 0 1.5 1.1h8.3a1.5 1.5 0 0 0 1.4-1.1L20 8H6.2" />
      <circle cx="9.5" cy="19.5" r="1.3" />
      <circle cx="17" cy="19.5" r="1.3" />
    </Svg>
  );
}

export function ChevronLeftIcon({ className = "size-[18px]" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <path d="M15 18l-6-6 6-6" />
    </Svg>
  );
}

export function CashIcon({ className = "size-5" }: IconProps) {
  return (
    <Svg className={className} width={2}>
      <rect x="2.5" y="6" width="19" height="12" rx="2" />
      <circle cx="12" cy="12" r="2.5" />
    </Svg>
  );
}

"use client";

import { startTransition, useSyncExternalStore } from "react";
import { useTheme } from "next-themes";
import { Sun, Moon, Monitor } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { withoutThemeTransitions } from "@/lib/disable-theme-transitions";

const options = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
] as const;

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const { theme, setTheme } = useTheme();
  const mounted = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );

  if (compact) {
    if (!mounted) {
      return <div className="h-7 w-7 rounded-md bg-muted animate-pulse" />;
    }
    const currentIdx = options.findIndex((o) => o.value === theme);
    const cur = options[currentIdx >= 0 ? currentIdx : 1];
    const next = options[(currentIdx >= 0 ? currentIdx + 1 : 0) % options.length];
    const CurIcon = cur.icon;
    return (
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label={`Theme: ${cur.label}. Switch to ${next.label}`}
        title={`Theme: ${cur.label} (click for ${next.label})`}
        onClick={() => {
          withoutThemeTransitions(() => {
            startTransition(() => setTheme(next.value));
          });
        }}
        className="h-7 w-7 text-muted-foreground hover:text-foreground"
      >
        <CurIcon className="h-3.5 w-3.5" aria-hidden="true" />
      </Button>
    );
  }

  if (!mounted) {
    return (
      <div className="grid grid-cols-3 gap-1">
        {options.map((opt) => (
          <div
            key={opt.value}
            className="h-8 rounded-lg bg-muted animate-pulse"
          />
        ))}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-3 gap-1" role="radiogroup" aria-label="Color theme">
      {options.map((opt) => {
        const Icon = opt.icon;
        const isActive = theme === opt.value;
        return (
          <Button
            key={opt.value}
            type="button"
            variant="outline"
            size="sm"
            role="radio"
            aria-checked={isActive}
            aria-label={`${opt.label} theme`}
            onClick={() => {
              withoutThemeTransitions(() => {
                startTransition(() => setTheme(opt.value));
              });
            }}
            className={cn(
              "h-8 px-2 text-xs",
              isActive && "bg-accent text-accent-foreground border-primary/40"
            )}
            title={opt.label}
          >
            <Icon className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="sr-only">{opt.label}</span>
          </Button>
        );
      })}
    </div>
  );
}

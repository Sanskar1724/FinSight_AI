import { useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";

import { Skeleton } from "@/components/ui/skeleton";
import { api, buildQuery } from "@/lib/api";
import type { SmartSearchResponse } from "@/lib/types";
import { cn, formatDate, formatINR } from "@/lib/utils";

interface SmartSearchPanelProps {
  query: string;
  start?: string;
  end?: string;
}

/** Results of a search by meaning, with totals over every matching row. */
export function SmartSearchPanel({ query, start, end }: SmartSearchPanelProps) {
  const trimmed = query.trim();
  const result = useQuery({
    queryKey: ["transactions", "smart-search", { trimmed, start, end }],
    queryFn: () =>
      api.get<SmartSearchResponse>(
        `/transactions/smart-search${buildQuery({ q: trimmed, start: start || undefined, end: end || undefined, limit: 8 })}`,
      ),
    enabled: trimmed.length >= 2,
  });

  if (trimmed.length < 2) {
    return (
      <p className="mt-3 rounded-xl border border-dashed border-border/70 p-3 text-xs text-muted-foreground">
        Type what you are looking for, such as “coffee”, “rides to office” or “phone bill”. Smart search
        matches by meaning as well as by words.
      </p>
    );
  }

  return (
    <div className="mt-3 animate-fade-in rounded-xl border border-primary/30 bg-primary/5 p-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Sparkles className="size-4 text-primary" />
        {result.isLoading ? (
          <Skeleton className="h-4 w-48" />
        ) : result.data ? (
          <>
            <span className="font-semibold">
              {result.data.total_matches} matching transaction{result.data.total_matches === 1 ? "" : "s"}
            </span>
            {result.data.expense_total > 0 && (
              <span className="text-muted-foreground">
                · spent <span className="font-semibold text-foreground">{formatINR(result.data.expense_total)}</span>
              </span>
            )}
            {result.data.income_total > 0 && (
              <span className="text-muted-foreground">
                · received{" "}
                <span className="font-semibold text-foreground">{formatINR(result.data.income_total)}</span>
              </span>
            )}
            <span className="ml-auto text-[11px] text-muted-foreground">{result.data.method}</span>
          </>
        ) : (
          <span className="text-muted-foreground">Smart search is unavailable right now.</span>
        )}
      </div>
      {result.data && result.data.hits.length > 0 && (
        <ul className="mt-2 divide-y divide-border/60 text-sm">
          {result.data.hits.map((hit) => (
            <li key={hit.id} className="flex items-center gap-3 py-1.5">
              <span className="w-20 shrink-0 text-xs text-muted-foreground">{formatDate(hit.occurred_on, "d MMM yy")}</span>
              <span className="min-w-0 flex-1 truncate">
                {hit.merchant} <span className="text-xs text-muted-foreground">· {hit.category}</span>
              </span>
              <span className="hidden text-[11px] text-muted-foreground sm:inline">by {hit.matched_by}</span>
              <span
                className={cn(
                  "shrink-0 font-medium tabular-nums",
                  hit.type === "income" ? "text-emerald-600 dark:text-emerald-400" : "",
                )}
              >
                {hit.type === "income" ? "+" : "−"}
                {formatINR(hit.amount)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

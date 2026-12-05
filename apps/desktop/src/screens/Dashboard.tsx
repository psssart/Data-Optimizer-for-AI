import { useEffect, useState } from "react";

import { call, type JobStats, type Manifest, type TokenTotals } from "@/api/client";
import { useBackend } from "@/backend/BackendContext";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useJobs } from "@/jobs/JobsContext";
import { isActive } from "@/jobs/state";
import { plural } from "@/lib/format";
import { compactTokens, pickTotals } from "@/lib/tokens";

interface Stat {
  label: string;
  value: string;
  note: string;
}

function tokensCard(totals: TokenTotals | null): Stat {
  const label = "Estimated tokens saved";
  if (!totals) return { label, value: "—", note: "estimate, not measured API usage" };
  const share =
    totals.saved < 0
      ? `optimized Markdown is ${Math.abs(totals.reduction_percent)} % longer`
      : `${totals.reduction_percent} % of ${compactTokens(totals.raw)} converted`;
  return {
    label,
    value: compactTokens(totals.saved),
    note:
      `${share} in ${plural(totals.files, "file")}, ${totals.tokenizer}` +
      `${totals.method === "approximation" ? " (approximation)" : ""}; ` +
      "estimate, not measured API usage",
  };
}

export function Dashboard({ manifest }: { manifest: Manifest | null }) {
  const { client } = useBackend();
  const { jobs, historyVersion } = useJobs();
  const [stats, setStats] = useState<JobStats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tokenizer, setTokenizer] = useState<string | null>(null);

  useEffect(() => {
    if (!client) return;
    // Only picks which tokenizer's totals to show; without it the most used one is shown.
    call(client.GET("/api/v1/settings")).then(
      (settings) => setTokenizer(settings.tokens.tokenizer),
      () => setTokenizer(null),
    );
  }, [client]);

  // Reload when a job finishes or is removed; running jobs show in the queue.
  useEffect(() => {
    if (!client) return;
    call(client.GET("/api/v1/jobs/stats")).then(
      (next) => {
        setStats(next);
        setError(null);
      },
      (exc: Error) => setError(exc.message),
    );
  }, [client, historyVersion]);

  const files = manifest?.entries?.length;
  const active = jobs.filter((j) => isActive(j.status)).length;
  const value = (n: number | undefined) => (n === undefined ? "—" : n.toLocaleString());
  const history = stats ? `over ${plural(stats.jobs, "job")} in the history` : "job history";
  const cards: Stat[] = [
    {
      label: "PDF files detected",
      value: value(files),
      note: manifest ? "from the last scan" : "scan a folder in File Explorer",
    },
    {
      label: "Files processed",
      value: value(stats?.files_processed),
      note: active > 0 ? `${plural(active, "job")} still active` : history,
    },
    {
      label: "Successful conversions",
      value: value(stats?.converted),
      note: stats?.skipped ? `${stats.skipped} skipped (output existed)` : history,
    },
    {
      label: "Failed conversions",
      value: value(stats?.failed),
      note: stats?.cancelled ? `${stats.cancelled} cancelled` : history,
    },
    { label: "Total pages", value: value(stats?.pages_converted), note: "in converted files" },
    tokensCard(stats ? pickTotals(stats.tokens, tokenizer) : null),
  ];

  return (
    <div>
      <ScreenHeader title="Dashboard" description="Overview of conversions so far." />
      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-4">
        {cards.map((stat) => (
          <Card key={stat.label} className="gap-2">
            <CardHeader>
              <CardDescription>{stat.label}</CardDescription>
              <CardTitle className="text-3xl tabular-nums">{stat.value}</CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-muted-foreground">{stat.note}</CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

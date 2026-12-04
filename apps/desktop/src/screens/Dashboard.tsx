import type { Manifest } from "@/api/client";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

interface Stat {
  label: string;
  value: string;
  note: string;
}

export function Dashboard({ manifest }: { manifest: Manifest | null }) {
  const files = manifest?.entries?.length;
  const stats: Stat[] = [
    {
      label: "PDF files detected",
      value: files === undefined ? "—" : String(files),
      note: manifest ? "from the last scan" : "scan a folder in File Explorer",
    },
    { label: "Successful conversions", value: "—", note: "available once engines land" },
    { label: "Failed conversions", value: "—", note: "available once engines land" },
    { label: "Total pages", value: "—", note: "counted during conversion" },
    { label: "Estimated tokens saved", value: "—", note: "estimate, not measured API usage" },
  ];

  return (
    <div>
      <ScreenHeader title="Dashboard" description="Overview of the current session." />
      <div className="grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-4">
        {stats.map((stat) => (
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

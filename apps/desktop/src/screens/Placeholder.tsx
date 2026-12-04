import { Construction } from "lucide-react";

import type { ScreenInfo } from "./registry";

export function Placeholder({ screen }: { screen: ScreenInfo }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
      <Construction className="size-10 text-muted-foreground" />
      <h2 className="text-lg font-semibold">{screen.title}</h2>
      <p className="max-w-md text-sm text-muted-foreground">
        Not built yet. Planned for {screen.plannedFor}
      </p>
    </div>
  );
}

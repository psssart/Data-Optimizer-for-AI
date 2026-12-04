import { useState } from "react";

import { Sidebar } from "@/components/layout/Sidebar";
import { ConversionScreen } from "@/screens/ConversionScreen";
import { Dashboard } from "@/screens/Dashboard";
import { FileExplorer, useExplorerState } from "@/screens/FileExplorer";
import { Placeholder } from "@/screens/Placeholder";
import { QueueScreen } from "@/screens/QueueScreen";
import { SCREENS, type ScreenId } from "@/screens/registry";
import { SettingsScreen } from "@/screens/SettingsScreen";

export default function App() {
  const [screen, setScreen] = useState<ScreenId>("explorer");
  // Lives here so a scan survives switching screens.
  const explorer = useExplorerState();
  const info = SCREENS.find((s) => s.id === screen) ?? SCREENS[0]!;

  return (
    <div className="flex h-screen overflow-hidden bg-background text-foreground">
      <Sidebar active={screen} onSelect={setScreen} />
      <main className="flex-1 overflow-y-auto p-8">
        {screen === "dashboard" && <Dashboard manifest={explorer.manifest} />}
        {screen === "explorer" && (
          <FileExplorer
            state={explorer}
            onConverting={() => setScreen("queue")}
            onOpenConversionSettings={() => setScreen("conversion")}
          />
        )}
        {screen === "conversion" && <ConversionScreen />}
        {screen === "queue" && <QueueScreen />}
        {screen === "settings" && <SettingsScreen />}
        {info.plannedFor && <Placeholder screen={info} />}
      </main>
    </div>
  );
}

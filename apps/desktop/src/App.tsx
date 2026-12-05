import { lazy, Suspense, useCallback, useState } from "react";

import { Sidebar } from "@/components/layout/Sidebar";
import { ConversionScreen } from "@/screens/ConversionScreen";
import { Dashboard } from "@/screens/Dashboard";
import { FileExplorer, useExplorerState } from "@/screens/FileExplorer";
import { Placeholder } from "@/screens/Placeholder";
import type { PreviewTarget } from "@/screens/PreviewScreen";
import { QualityScreen } from "@/screens/QualityScreen";
import { QueueScreen } from "@/screens/QueueScreen";
import { SCREENS, type ScreenId } from "@/screens/registry";
import { SettingsScreen } from "@/screens/SettingsScreen";

// pdf.js, KaTeX and the Markdown renderer load only when the preview is first opened.
const PreviewScreen = lazy(() =>
  import("@/screens/PreviewScreen").then((m) => ({ default: m.PreviewScreen })),
);

export default function App() {
  const [screen, setScreen] = useState<ScreenId>("explorer");
  // Lives here so a scan survives switching screens.
  const explorer = useExplorerState();
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget | null>(null);
  const info = SCREENS.find((s) => s.id === screen) ?? SCREENS[0]!;

  const openPreview = useCallback((output: string, file: string, page?: number) => {
    setPreviewTarget({ output, file, page });
    setScreen("preview");
  }, []);
  const defaultOutput = explorer.manifest?.output_root ?? explorer.output;
  // The folder the report was last shown for, else the one previewed or scanned.
  const [qualityOutput, setQualityOutput] = useState<string | null>(null);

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
            onPreview={openPreview}
          />
        )}
        {screen === "conversion" && <ConversionScreen />}
        {screen === "queue" && <QueueScreen onPreview={openPreview} />}
        {screen === "preview" && (
          <Suspense fallback={null}>
            <PreviewScreen
              target={previewTarget ?? { output: defaultOutput, file: null }}
              onTargetChange={setPreviewTarget}
            />
          </Suspense>
        )}
        {screen === "quality" && (
          <QualityScreen
            output={qualityOutput ?? previewTarget?.output ?? defaultOutput}
            onOutputChange={setQualityOutput}
            onOpen={openPreview}
          />
        )}
        {screen === "settings" && <SettingsScreen />}
        {info.plannedFor && <Placeholder screen={info} />}
      </main>
    </div>
  );
}

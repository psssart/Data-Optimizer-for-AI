import { lazy, Suspense, useCallback, useState } from "react";

import { Sidebar } from "@/components/layout/Sidebar";
import { ConversionScreen } from "@/screens/ConversionScreen";
import { Dashboard } from "@/screens/Dashboard";
import { FileExplorer, useExplorerState } from "@/screens/FileExplorer";
import type { PreviewTarget } from "@/screens/PreviewScreen";
import { QualityScreen } from "@/screens/QualityScreen";
import type { ScreenId } from "@/screens/registry";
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

  const openPreview = useCallback(
    (output: string, file: string, variant?: string | null, page?: number) => {
      setPreviewTarget({ output, file, variant, page });
      setScreen("preview");
    },
    [],
  );
  const defaultOutput = explorer.manifest?.output_root ?? explorer.output;
  // The folder the report was last shown for, else the one previewed or scanned.
  const [qualityOutput, setQualityOutput] = useState<string | null>(null);

  return (
    <div className="flex h-screen overflow-hidden bg-background text-foreground">
      <Sidebar active={screen} onSelect={setScreen} />
      <main className="flex-1 overflow-y-auto px-8 py-6">
        {screen === "dashboard" && <Dashboard />}
        {screen === "explorer" && (
          <FileExplorer
            state={explorer}
            onOpenConversionSettings={() => setScreen("conversion")}
            onOpenSettings={() => setScreen("settings")}
            onPreview={openPreview}
          />
        )}
        {screen === "conversion" && <ConversionScreen />}
        {screen === "preview" && (
          <Suspense fallback={null}>
            <PreviewScreen
              target={previewTarget ?? { output: defaultOutput, file: null }}
              onTargetChange={setPreviewTarget}
              onOpenSettings={() => setScreen("settings")}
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
      </main>
    </div>
  );
}

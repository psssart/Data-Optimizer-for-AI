import type { EngineStatus } from "@/api/client";
import { humanSize } from "@/lib/format";

type EngineSize = NonNullable<EngineStatus["size"]>;

/** What to show next to an engine's install button: the measured size, or an estimate. */
export function engineSizeLabel(
  size: EngineSize | undefined,
): { text: string; title: string } | null {
  if (!size) return null;
  if (size.measured != null) {
    return { text: humanSize(size.measured), title: "Disk space this install takes" };
  }
  if (size.estimate == null) return null;
  const cpu = humanSize(size.estimate);
  if (size.estimate_gpu == null) {
    return { text: `≈ ${cpu}`, title: `About ${cpu} to download and install` };
  }
  const gpu = humanSize(size.estimate_gpu);
  return {
    text: `≈ ${cpu} – ${gpu}`,
    title: `About ${cpu} to download and install, or ${gpu} with NVIDIA GPU support`,
  };
}

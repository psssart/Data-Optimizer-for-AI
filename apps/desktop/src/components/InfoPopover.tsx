import { Info } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/** An info icon that opens details on click; `label` names it for screen readers. */
export function InfoPopover({
  label,
  align = "start",
  className,
  children,
}: {
  label: string;
  align?: "start" | "center" | "end";
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="icon" className="size-6" aria-label={label} title={label}>
          <Info className="size-4 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align={align} className={className}>
        {children}
      </PopoverContent>
    </Popover>
  );
}

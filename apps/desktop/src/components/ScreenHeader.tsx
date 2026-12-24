export function ScreenHeader({
  title,
  info,
  description,
  actions,
}: {
  title: string;
  /** Shown right after the title, such as an `InfoPopover`. */
  info?: React.ReactNode;
  description?: string;
  actions?: React.ReactNode;
}) {
  return (
    <header className="flex items-start justify-between gap-4">
      <div>
        <div className="flex items-center gap-1">
          <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
          {info}
        </div>
        {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions}
    </header>
  );
}

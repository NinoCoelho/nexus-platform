// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { TriangleAlert } from "lucide-react";
import { useT } from "../../i18n";
import { WidgetBody } from "./widgets";
import { gridPlacement, sortWidgets, type SnapshotWidget } from "./model";

/** Body of a widget (data or error): shared between the viewer and the editor's preview/edit. */
export function WidgetContent({ widget }: { widget: SnapshotWidget }) {
  const { t } = useT();
  if (widget.error)
    return <div className="dash-error"><TriangleAlert size={14} aria-hidden /> {t("dashboards.widget.error")}<small>{widget.error}</small></div>;
  return <WidgetBody widget={widget} />;
}

/** Read-only 12-column grid (the public viewer and the editor preview). */
export function DashboardGrid({ widgets }: { widgets: SnapshotWidget[] }) {
  return (
    <main className="dash-grid">
      {sortWidgets(widgets).map((w) => {
        const p = gridPlacement(w);
        return (
          <section
            key={w.id}
            className="dash-widget"
            style={{ "--dash-col": p.col, "--dash-row": p.row, "--dash-h": p.h } as React.CSSProperties}
          >
            {w.title && <h2 className="dash-widget-title">{w.title}</h2>}
            <div className="dash-widget-body"><WidgetContent widget={w} /></div>
          </section>
        );
      })}
    </main>
  );
}

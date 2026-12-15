import { useT } from "../../../../i18n";

export default function EmptyViz({ height = 280, label }: { height?: number; label?: string }) {
  const { t } = useT();
  return (
    <div className="aw-viz-empty" style={{ height }}>
      {label ?? t("apps.viz.noData")}
    </div>
  );
}

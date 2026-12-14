export default function EmptyViz({ height = 280, label = "Sem dados para exibir" }: { height?: number; label?: string }) {
  return (
    <div className="aw-viz-empty" style={{ height }}>
      {label}
    </div>
  );
}

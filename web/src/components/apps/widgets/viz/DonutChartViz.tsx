// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { VizProps } from "./types";
import PieChartViz from "./PieChartViz";

// O original só reconhecia donut via config.donut; viz_type "donut" também deve furar o centro.
export default function DonutChartViz(props: VizProps) {
  return <PieChartViz {...props} config={{ ...props.config, donut: true }} />;
}

// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import type { VizProps } from "./types";
import PieChartViz from "./PieChartViz";

// The original only recognized donut via config.donut; viz_type "donut" must also punch the center hole.
export default function DonutChartViz(props: VizProps) {
  return <PieChartViz {...props} config={{ ...props.config, donut: true }} />;
}

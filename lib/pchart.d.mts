export const PCHART_BASELINE: { p: number; n: number; ucl: number; lcl: number };
export const PCHART_BASELINE_SOURCE: string;

export type PChartPoint = {
  date: string;
  n: number;
  d: number;
  p: number | null;
  ucl: number | null;
  lcl: number | null;
  special_cause: boolean;
  signal_type: "above_ucl" | "below_lcl" | "none";
};

export function computePChart(
  dailySeries: Array<{ date?: string; total_events?: number; defect_events?: number }>,
  options?: { baselineP?: number }
): {
  points: PChartPoint[];
  metadata: Record<string, unknown>;
};

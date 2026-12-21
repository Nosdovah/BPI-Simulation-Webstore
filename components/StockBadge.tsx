import { formatNumber } from "@/lib/format";

export function StockBadge({
  value,
  label,
  error,
  aware,
}: {
  value: number | null;
  label: string | null;
  error: string | null;
  aware: boolean;
}) {
  if (error) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[12px] text-alert">
        <span className="inline-block h-[6px] w-[6px] rounded-full bg-alert" />
        {error}
      </span>
    );
  }

  if (value === null) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[12px] text-muted">
        <span className="inline-block h-[6px] w-[6px] rounded-full bg-muted" />
        Stok tidak diketahui
      </span>
    );
  }

  const soldOut = value <= 0;
  const dot = soldOut ? "bg-alert" : "bg-success";
  const text = soldOut ? "text-alert" : "text-smoke";

  return (
    <span
      className={`inline-flex items-center gap-1.5 text-[12px] ${text}`}
      title={label ?? (aware ? "Dihitung dari stok komponen pembatas" : "Stok tersedia dari sistem inventori")}
    >
      <span className={`inline-block h-[6px] w-[6px] rounded-full ${dot}`} />
      {soldOut ? "Habis" : `Stok ${formatNumber(value)}`}
    </span>
  );
}

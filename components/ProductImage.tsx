function hash(input: string): number {
  let h = 0;
  for (let i = 0; i < input.length; i++) h = (h * 33 + input.charCodeAt(i)) | 0;
  return Math.abs(h);
}

function initials(name: string): string {
  const clean = name.replace(/^Octarine\s*[—-]\s*/i, "");
  const words = clean.split(/[\s+]+/).filter(Boolean);
  return words.slice(0, 2).map((w) => w[0]?.toUpperCase() ?? "").join("");
}

/** Palet aksen yang selaras dengan situs referensi: hangat, lembut, tidak mencolok. */
const ACCENTS: Array<[number, number]> = [
  [26, 62], // amber
  [8, 66], // blush
  [330, 52], // rose
  [292, 40], // mauve
  [200, 45], // aqua
  [46, 70], // gold
  [160, 32], // sage
  [252, 40], // lilac
];

export function accentOf(imageKey: string): [number, number] {
  return ACCENTS[hash(imageKey) % ACCENTS.length];
}

export function BottleArt({
  hue,
  sat,
  label,
  className = "",
  uid = "b",
}: {
  hue: number;
  sat: number;
  label: string;
  className?: string;
  uid?: string;
}) {
  const bodyId = `body-${uid}`;
  const liquidId = `liquid-${uid}`;
  const capId = `cap-${uid}`;
  return (
    <svg
      viewBox="0 0 200 300"
      className={className}
      role="img"
      aria-label={label}
      xmlns="http://www.w3.org/2000/svg"
    >
      <defs>
        <linearGradient id={capId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#3a322c" />
          <stop offset="100%" stopColor="#12100e" />
        </linearGradient>
        <linearGradient id={bodyId} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#ffffff" stopOpacity="0.95" />
          <stop offset="55%" stopColor="#f6f1ea" stopOpacity="0.85" />
          <stop offset="100%" stopColor="#e8dfd4" stopOpacity="0.9" />
        </linearGradient>
        <linearGradient id={liquidId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={`hsl(${hue} ${sat}% 74%)`} />
          <stop offset="100%" stopColor={`hsl(${hue} ${sat}% 52%)`} />
        </linearGradient>
      </defs>

      <ellipse cx="100" cy="286" rx="58" ry="7" fill="#181818" opacity="0.08" />

      {/* tutup */}
      <rect x="78" y="12" width="44" height="36" rx="4" fill={`url(#${capId})`} />
      <rect x="82" y="16" width="7" height="28" rx="3" fill="#ffffff" opacity="0.18" />
      <rect x="84" y="48" width="32" height="10" rx="2" fill="#d8d0c5" />

      {/* badan botol */}
      <rect
        x="52"
        y="58"
        width="96"
        height="216"
        rx="20"
        fill={`url(#${bodyId})`}
        stroke="#ffffff"
        strokeOpacity="0.7"
      />
      {/* cairan parfum */}
      <rect x="59" y="112" width="82" height="154" rx="14" fill={`url(#${liquidId})`} opacity="0.9" />
      {/* pantulan kaca */}
      <rect x="62" y="68" width="11" height="194" rx="5" fill="#ffffff" opacity="0.5" />
      <rect x="132" y="76" width="5" height="176" rx="2.5" fill="#ffffff" opacity="0.25" />

      {/* label */}
      <rect x="68" y="146" width="64" height="78" rx="2" fill="#ffffff" fillOpacity="0.94" />
      <text
        x="100"
        y="176"
        textAnchor="middle"
        fontFamily="'Kumbh Sans', Helvetica, Arial, sans-serif"
        fontSize="24"
        fontWeight="600"
        fill="#181818"
      >
        {label}
      </text>
      <text
        x="100"
        y="191"
        textAnchor="middle"
        fontFamily="'Kumbh Sans', Helvetica, Arial, sans-serif"
        fontSize="6.5"
        letterSpacing="1.6"
        fill="#4d4e4f"
      >
        OCTARINE
      </text>
      <text
        x="100"
        y="210"
        textAnchor="middle"
        fontFamily="'Kumbh Sans', Helvetica, Arial, sans-serif"
        fontSize="4.6"
        letterSpacing="0.8"
        fill="#a0a0a0"
      >
        EAU DE PARFUM
      </text>
    </svg>
  );
}

export function ProductImage({
  imageKey,
  name,
  isBundle = false,
  className = "",
  size = "md",
}: {
  imageKey: string;
  name: string;
  isBundle?: boolean;
  className?: string;
  size?: "sm" | "md" | "lg";
}) {
  const [hue, sat] = accentOf(imageKey);
  const uid = `${hash(imageKey)}`;
  const bottleH = size === "lg" ? "h-[70%]" : size === "sm" ? "h-[80%]" : "h-[76%]";

  return (
    <div
      className={`relative flex items-center justify-center overflow-hidden ${className}`}
      style={{
        background: `linear-gradient(160deg, hsl(${hue} ${Math.round(sat * 0.45)}% 97%) 0%, hsl(${hue} ${Math.round(sat * 0.35)}% 90%) 100%)`,
      }}
      aria-label={name}
      role="img"
    >
      <div
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            "radial-gradient(65% 55% at 50% 28%, rgba(255,255,255,0.75), rgba(255,255,255,0) 70%)",
        }}
      />
      <BottleArt
        hue={hue}
        sat={sat}
        label={initials(name)}
        uid={uid}
        className={`relative ${bottleH} w-auto drop-shadow-[0_16px_18px_rgba(24,24,24,0.10)]`}
      />
      {isBundle ? (
        <span className="absolute left-3 top-3 rounded-[4px] bg-white/90 px-2 py-1 text-[10px] font-semibold uppercase leading-none tracking-widest2 text-ink">
          Bundling
        </span>
      ) : null}
    </div>
  );
}

// Small pieces shared by the Bookings tabs.
/** The answer's `range` is the one the request asked for: never show one range's numbers under another's selection. */
export const isFor = (range: any, want: Record<string, string | number>) =>
  want.from ? range?.preset === "custom" && range.from === want.from && range.to === want.to : range?.preset === want.range;

export function Chips<T extends string>({ value, options, onChange }: {
  value: T; options: [T, string][]; onChange: (v: T) => void;
}) {
  return (
    <div className="chips">
      {options.map(([k, l]) => (
        <button key={k} type="button" className={`chip-btn${value === k ? " on" : ""}`} onClick={() => onChange(k)}>{l}</button>
      ))}
    </div>
  );
}


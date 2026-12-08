// Small pieces shared by the Bookings tabs.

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


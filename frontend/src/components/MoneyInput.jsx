/** Campo de pesos: muestra 15.000 mientras se escribe y entrega solo los dígitos ("15000"). */
export default function MoneyInput({ value, onChange, placeholder, ...rest }) {
  const digits = v => String(v ?? '').replace(/\D/g, '').replace(/^0+(?=\d)/, '').slice(0, 9);
  const dots = v => digits(v).replace(/\B(?=(\d{3})+$)/g, '.');
  return (
    <input
      className="input"
      type="text"
      inputMode="numeric"
      autoComplete="off"
      {...rest}
      placeholder={/^\d+$/.test(String(placeholder ?? '')) ? dots(placeholder) : placeholder}
      value={dots(value)}
      onChange={e => onChange(digits(e.target.value))}
    />
  );
}

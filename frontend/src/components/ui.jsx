export function Panel({ id, eyebrow, title, subtitle, children, className = '' }) {
  return (
    <section className={`panels ${className}`} id={id}>
      <div className="panel-heading">
        {eyebrow && <span className="eyebrow">{eyebrow}</span>}
        <h2>{title}</h2>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {children}
    </section>
  );
}

export function Button({ children, primary = false, ...props }) {
  return (
    <button className={primary ? 'button primary' : 'button'} type="button" {...props}>
      {children}
    </button>
  );
}

export function Field({ label, children, help }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {help && <small>{help}</small>}
    </label>
  );
}

export function Note({ children }) {
  return <p className="note">{children}</p>;
}

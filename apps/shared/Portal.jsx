export function Portal({staff, destination, children}) {
  const role = staff ? "Staff console" : "Storefront";
  return (
    <main id="main-content" className="access">
      <section className="story">
        <strong><i aria-hidden="true">L</i> LoomCommerce</strong>
        <div>
          <small>{staff ? "Learning workspace" : "Personal shopping"}</small>
          <h1>{staff ? <>Help shoppers<br/>find answers.</> : <>Find what<br/>fits your life.</>}</h1>
          <p>{staff ? "Review questions, check your answers and publish them for the next shopper." : "Tell us what you need. Compare prices, check details and pick up where you left off."}</p>
        </div>
        <svg aria-hidden="true" viewBox="0 0 650 200" width="100%" fill="none" stroke="var(--accent)">
          {Array.from({length:32},(_,i)=><path key={i} opacity={0.3+i/55} d={'M-5 '+(35+i*5)+' C170 '+(360-i*10)+' 410 '+(-160+i*12)+' 660 '+(70+i*3)}/>)}
        </svg>
      </section>
      <section className="signin"><div>
        <nav><strong>{role}</strong>{destination && <a href={destination}>{staff ? "Storefront" : "Staff console"} ↗</a>}</nav>
        {children}
      </div></section>
    </main>
  );
}

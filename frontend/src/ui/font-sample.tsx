import { useEffect, useRef, useState } from "react";

/** A row's words drawn in a font, `family`, once the row is on screen, so a
 *  long list of fonts downloads only those it shows. */
export const FontSample = ({ family, children }: { family?: string; children: string }) => {
  const ref = useRef<HTMLSpanElement>(null);
  const [seen, setSeen] = useState(false);

  useEffect(() => {
    if (!family || !ref.current) return;
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      setSeen(true);
      observer.disconnect();
    });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [family]);

  return (
    <span ref={ref} className="block truncate" style={seen ? { fontFamily: family } : undefined}>
      {children}
    </span>
  );
};

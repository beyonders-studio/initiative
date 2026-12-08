import { useEffect, useRef } from "react";

import { usePictureRequest, WIDGET_ID_ATTR } from "@/lib/widgets/pictures";

/** A document's widget block on the page, answering an export's picture
 *  request as the page's own does: its copy, drawn at the width asked. */
export function WidgetOnPage({ id }: { id: string }) {
  const picture = usePictureRequest(id);
  const copy = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (picture && copy.current) picture.drawn(copy.current);
  }, [picture]);
  return (
    <div {...{ [WIDGET_ID_ATTR]: id }}>
      {picture && <div ref={copy} data-picture-width={picture.width} />}
    </div>
  );
}

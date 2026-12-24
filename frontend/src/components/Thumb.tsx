import { useState } from "react";

import { itemIcon } from "../lib/categories";

// A product's photo from Swiggy, or an icon for what it is when there is none (or it
// does not load). Give it a key of the photo's address so a new photo is tried again.

export default function Thumb({
  src,
  name,
  category = "",
  className = "",
}: {
  src: string | null | undefined;
  name: string;
  category?: string;
  className?: string;
}) {
  const [broken, setBroken] = useState(false);
  if (src && !broken) {
    return (
      <img
        src={src}
        alt=""
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        onError={() => setBroken(true)}
        className={`bg-white object-contain p-1.5 ${className}`}
      />
    );
  }
  return (
    <span aria-hidden="true" className={`grid place-items-center bg-tint ${className}`}>
      {itemIcon(name, category)}
    </span>
  );
}

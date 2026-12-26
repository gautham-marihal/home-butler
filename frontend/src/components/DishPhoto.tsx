import { useEffect, useState } from "react";

import { getDishPhoto } from "../lib/api";
import type { Dish, DishPhoto as Photo } from "../lib/types";

// A dish's photo: from Unsplash (credited to its photographer, as Unsplash asks), an AI
// picture (said so on it), or a plain tile with the dish's first letter when there is
// none. Each dish asks for its photo on its own, once per page visit, so the assistant's
// reply never waits for photos.

const asked = new Map<number, Promise<Photo | null>>();

function photoOf(dish: Dish) {
  let found = asked.get(dish.id);
  if (!found) {
    found = getDishPhoto(dish.id)
      .then((answer) => answer.photo)
      .catch(() => null); // no photo is fine: the tile shows instead
    asked.set(dish.id, found);
  }
  return found;
}

const UNSPLASH = "https://unsplash.com/?utm_source=pantrio&utm_medium=referral";

// "Photo by [name] on Unsplash", with both links, as Unsplash's guidelines ask
export function PhotoCredit({ photo, className = "" }: { photo: Photo; className?: string }) {
  if (photo.source === "ai") return <span className={className}>AI picture</span>;
  return (
    <span className={className}>
      Photo by{" "}
      <a href={photo.photographer_url ?? UNSPLASH} target="_blank" rel="noreferrer" className="underline underline-offset-2">
        {photo.photographer}
      </a>{" "}
      on{" "}
      <a href={UNSPLASH} target="_blank" rel="noreferrer" className="underline underline-offset-2">
        Unsplash
      </a>
    </span>
  );
}

export default function DishPhoto({
  dish,
  className = "",
  children,
  onPhoto,
}: {
  dish: Dish;
  className?: string;
  children?: React.ReactNode; // chips laid over the photo
  onPhoto?: (photo: Photo | null) => void; // for a credit shown outside the photo
}) {
  const [photo, setPhoto] = useState<Photo | null>(dish.photo);
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    if (dish.photo) {
      onPhoto?.(dish.photo);
      return;
    }
    let live = true;
    void photoOf(dish).then((found) => {
      if (!live) return;
      setPhoto(found);
      onPhoto?.(found);
    });
    return () => {
      live = false;
    };
    // Asked once per dish; onPhoto is a callback, not a reason to ask again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dish.id, dish.photo]);

  const shown = photo && !broken ? photo : null;
  return (
    <span className={`relative block overflow-hidden bg-tint ${className}`}>
      {shown ? (
        <img
          src={shown.url}
          alt={shown.alt ?? dish.name}
          loading="lazy"
          decoding="async"
          onError={() => setBroken(true)}
          className="size-full object-cover"
        />
      ) : (
        <span aria-hidden="true" className="grid size-full place-items-center font-display text-4xl text-link/50">
          {dish.name.charAt(0)}
        </span>
      )}
      {children}
    </span>
  );
}

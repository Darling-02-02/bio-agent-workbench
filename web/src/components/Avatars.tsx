import { useState } from "react";
import type { User } from "../types";

export const PET_PORTRAIT = "/pet/biologist-chibi.png?v=2";

export function PetAvatar({ className }: { className: string }) {
  return (
    <span className={className + " pet-avatar"}>
      <img src={PET_PORTRAIT} alt="肥鱼科研助手" draggable={false} />
    </span>
  );
}

export function AccountAvatar({ user, className }: { user: User | null; className: string }) {
  const [failedSrc, setFailedSrc] = useState("");
  const src = user?.avatar_url;
  const name = user?.github_login || user?.name || "你";
  if (!src || src === failedSrc) {
    return <span className={className + " avatar-initial"}>{Array.from(name)[0]}</span>;
  }
  return (
    <img key={src} className={className} src={src} alt={name} referrerPolicy="no-referrer"
      onError={() => setFailedSrc(src)} />
  );
}

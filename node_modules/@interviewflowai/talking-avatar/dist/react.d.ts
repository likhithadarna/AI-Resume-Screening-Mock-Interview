import { type CSSProperties } from "react";
import type { MorphTargetMap } from "./renderer";
import { TalkingAvatar, type AvatarStatus } from "./TalkingAvatar";
export interface TalkingAvatarViewProps {
    /** A .glb avatar with Oculus viseme morph targets. Default: AVATARS.female. Changing it swaps the avatar. */
    avatarUrl?: string;
    /** See TalkingAvatarOptions.morphTargets. Applied with avatarUrl. */
    morphTargets?: MorphTargetMap;
    /** Live audio to play and lip sync (e.g. a WebRTC stream). Pass null/undefined to stop. */
    stream?: MediaStream | null;
    /** Behaviour while not speaking: "listening" (default) or "thinking". */
    status?: AvatarStatus;
    /** See TalkingAvatarOptions.modelUrl. Read on mount. */
    modelUrl?: string;
    /** See TalkingAvatarOptions.streamDelayMs. Read on mount. */
    streamDelayMs?: number;
    onError?: (error: Error) => void;
    className?: string;
    style?: CSSProperties;
}
/**
 * React wrapper around TalkingAvatar. The ref is the TalkingAvatar instance (null until mounted), for
 * `ref.current?.speak(url)`.
 */
export declare const TalkingAvatarView: import("react").ForwardRefExoticComponent<TalkingAvatarViewProps & import("react").RefAttributes<TalkingAvatar | null>>;

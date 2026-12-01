import { type MorphTargetMap } from "./renderer";
/** This package version's copy of the lip-sync model on jsDelivr. Self-host it (see `modelUrl`) in production. */
export declare const DEFAULT_MODEL_URL: string;
/**
 * The built-in 3D avatars (Microsoft Rocketbox, MIT), this package version's copies on jsDelivr. Pass one as
 * `avatarUrl`; the female one is the default. Self-host them like the model (`@interviewflowai/talking-avatar/avatars/*`).
 */
export declare const AVATARS: {
    female: string;
    male: string;
};
export interface TalkingAvatarOptions {
    /** Element the avatar fills. It needs a size (the canvas follows it). */
    container: HTMLElement;
    /**
     * A .glb avatar with Oculus viseme morph targets (viseme_aa, viseme_PP, …), or see `morphTargets`.
     * Default: AVATARS.female; AVATARS.male is the other built-in one.
     */
    avatarUrl?: string;
    /**
     * For avatars whose morph targets have other names: the avatar's name(s) for each standard name the SDK drives,
     * e.g. `{ viseme_PP: ["MouthClosed"], eyeBlinkLeft: "Blink_L" }`. Avatars named h_expressions.*_h are mapped
     * automatically.
     */
    morphTargets?: MorphTargetMap;
    /** Where to load the lip-sync model (viseme-model.bin) from. Default: DEFAULT_MODEL_URL. */
    modelUrl?: string;
    /**
     * How long an attached stream is delayed before it plays, in ms. The model hears each sound this long before
     * the listener does, so the mouth can move into it in time. Lower = less latency, rougher lip sync. Default 150.
     */
    streamDelayMs?: number;
    /** Errors from background work (avatar loading, audio analysis). Default: console.error. */
    onError?: (error: Error) => void;
}
/** What the avatar does while it isn't speaking (speaking is detected from its audio). */
export type AvatarStatus = "listening" | "thinking";
/**
 * A 3D avatar whose mouth follows any audio. Give it a container and an avatar URL, then either
 * `attachStream(mediaStream)` (live audio, e.g. WebRTC) or `speak(audio)` (a clip). The avatar plays the audio
 * itself; don't also play it elsewhere. Call those from a user gesture (or after one) so the browser allows sound.
 */
export declare class TalkingAvatar {
    /** Resolves when the first avatar is on screen; rejects if it fails to load. */
    readonly ready: Promise<void>;
    private readonly renderer;
    private readonly modelUrl;
    private readonly streamDelayS;
    private readonly onError;
    private context;
    private contextReady;
    private events;
    private segments;
    private stream;
    private speech;
    private streamToken;
    private speechToken;
    private status;
    private disposed;
    constructor(options: TalkingAvatarOptions);
    /**
     * How the avatar behaves while it isn't speaking: "listening" (default) or "thinking" (e.g. while your agent is
     * generating a reply). Speaking is detected automatically from its audio and takes priority.
     */
    setStatus(status: AvatarStatus): void;
    /** Swap the avatar (with its own `morphTargets`, if it needs them). Resolves when the new one is on screen. */
    setAvatar(url: string, morphTargets?: MorphTargetMap): Promise<void>;
    /**
     * Lip sync a live audio stream (WebRTC, getUserMedia, captureStream…). The avatar plays it, `streamDelayMs`
     * late. Replaces any previously attached stream.
     */
    attachStream(stream: MediaStream): Promise<void>;
    /** Stop playing and lip syncing the attached stream. */
    detachStream(): void;
    /**
     * Play a clip (URL, encoded bytes or Blob, in any format the browser decodes) with lip sync. The whole clip is
     * analysed before it starts, so the mouth anticipates every sound. Resolves when it ends or is stopped.
     */
    speak(audio: string | ArrayBuffer | Blob): Promise<void>;
    /** Stop any clip started with speak(). */
    stopSpeaking(): void;
    /** Release the renderer, audio and model references. The instance can't be used afterwards. */
    dispose(): void;
    private audioContext;
    private addEvent;
    /** The audio-context time (ms) currently coming out of the speakers. */
    private heardMs;
    private frameNow;
}

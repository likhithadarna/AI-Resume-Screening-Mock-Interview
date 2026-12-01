/**
 * Avatar morph target name(s) to use for each standard name the SDK drives (viseme_aa … viseme_U, eyeBlinkLeft,
 * eyeBlinkRight, browInnerUp, jawOpen, mouthFunnel, mouthPucker, mouthRollLower, mouthClose, mouthPressLeft,
 * mouthPressRight). Unlisted names are used as they are; [] turns one off.
 */
export type MorphTargetMap = Record<string, string | string[]>;
/** What the avatar is doing: speaking (its audio is sounding), listening, or thinking (set by the app). */
export type Mode = "speaking" | "listening" | "thinking";
export declare class AvatarRenderer {
    private readonly container;
    private readonly getFrame;
    private readonly renderer;
    private readonly scene;
    private readonly camera;
    private readonly pmrem;
    private readonly keyLight;
    private readonly fillLight;
    private readonly resizeObserver;
    private readonly clock;
    private model;
    private faceMeshes;
    private face;
    private morphMap;
    private frame;
    private loadId;
    private disposed;
    private blinkAt;
    private nextBlinkAt;
    private brow;
    constructor(container: HTMLElement, getFrame: () => {
        visemes: Record<string, number>;
        mode: Mode;
    });
    /** Load (or replace) the avatar. Resolves when it is on screen. */
    load(url: string, morphTargets?: MorphTargetMap): Promise<void>;
    dispose(): void;
    private readonly tick;
    /** The avatar's morph target name(s) for a standard name. */
    private targets;
    private applyMouth;
    private applyBlinkAndBrows;
    private setMorph;
    private frameFace;
    private resize;
}

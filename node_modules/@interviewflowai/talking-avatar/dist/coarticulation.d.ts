export type Segment = {
    viseme: string;
    start: number;
    end: number;
    lipHeavy: boolean;
    level: number;
};
/** Build viseme segments from (viseme ID, ms) events in audio order. */
export declare function buildSegments(events: {
    id: number;
    ms: number;
}[]): Segment[];
/** Oculus viseme weights (names without `viseme_`) at `t` ms into the utterance audio. */
export declare function mouthAt(segments: Segment[], t: number): Record<string, number>;
/** Whether the voice is sounding at `t` (or paused for less than SPEAKING_HOLD_MS), from time-ordered events. */
export declare function isSpeakingAt(events: {
    id: number;
    ms: number;
}[], t: number): boolean;

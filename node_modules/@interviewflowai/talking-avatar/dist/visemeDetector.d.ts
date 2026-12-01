import { type VisemeModel } from "./visemeModel";
export type VisemeEvent = {
    id: number;
    ms: number;
};
/** Audio at any sample rate in, viseme changes out, timed from `startMs` (the time of the first sample pushed). */
export declare class VisemeDetector {
    private readonly model;
    private readonly inRate;
    private readonly startMs;
    private readonly onViseme;
    private readonly resampler;
    private readonly stream;
    private frames;
    private last;
    private candidate;
    private candidateRun;
    constructor(model: VisemeModel, inRate: number, startMs: number, onViseme: (event: VisemeEvent) => void);
    push(samples: Float32Array): void;
    /** Push silence through so the last sounds (held back by the model's lookahead) are reported. */
    flush(): void;
    private onFrame;
}

export type VisemeModel = {
    SR: number;
    WIN: number;
    HOP: number;
    NFFT: number;
    N_MELS: number;
    FMIN: number;
    FMAX: number;
    LOG_FLOOR: number;
    channels: number;
    kernel: number;
    dilations: number[];
    lookahead: number;
    classes: number;
    tensors: Record<string, Float32Array>;
};
/** Parse model.bin: uint32 header length, JSON header, float32 tensors. */
export declare function parseVisemeModel(buffer: ArrayBuffer): VisemeModel;
export declare class VisemeStream {
    private readonly m;
    private readonly window;
    private readonly filters;
    private readonly frame;
    private filled;
    private sinceHop;
    private readonly re;
    private readonly im;
    private readonly mel;
    private readonly history;
    private x;
    private y;
    private readonly logits;
    constructor(m: VisemeModel);
    /** Feed 16 kHz samples; calls onFrame(visemeId) once per completed 10 ms frame. */
    push(samples: Float32Array, onFrame: (viseme: number) => void): void;
    private step;
}

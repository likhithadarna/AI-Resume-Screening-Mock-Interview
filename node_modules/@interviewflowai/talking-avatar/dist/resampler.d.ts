export declare class Resampler {
    private readonly step;
    private readonly half;
    private readonly kernels;
    private input;
    private pos;
    constructor(inRate: number, outRate: number);
    push(samples: Float32Array): Float32Array;
}

"""Build the V2 FP16 range network on the target GPU."""
import time
import tensorrt as trt
from runtime import D


def keep_normalisation_fp32(network):
    """fp16 build: normalisation layers compute in fp32 (I/O fp16). Returns (normalisation, pinned).

    Without normalisation layers (an ONNX with decomposed norms) the reductions and their pow / sqrt
    are pinned to fp32 instead (needs OBEY_PRECISION_CONSTRAINTS)."""
    layers = [network.get_layer(i) for i in range(network.num_layers)]
    norms = [layer for layer in layers if layer.type == trt.LayerType.NORMALIZATION]
    for layer in norms:
        layer.__class__ = trt.INormalizationLayer
        layer.compute_precision = trt.float32
    if norms:
        return len(norms), 0
    pinned = 0
    for layer in layers:
        kind = layer.type
        if kind == trt.LayerType.ELEMENTWISE:
            layer.__class__ = trt.IElementWiseLayer
            hit = layer.op == trt.ElementWiseOperation.POW
        elif kind == trt.LayerType.UNARY:
            layer.__class__ = trt.IUnaryLayer
            hit = layer.op == trt.UnaryOperation.SQRT
        else:
            hit = kind == trt.LayerType.REDUCE
        if hit:
            layer.precision = trt.float32
            for o in range(layer.num_outputs):
                layer.set_output_type(o, trt.float32)
            pinned += 1
    return 0, pinned


def build(onnx_path, engine_path, fp16=True):
    logger = trt.Logger(trt.Logger.WARNING)
    builder = trt.Builder(logger)
    network = builder.create_network(
        1 << int(trt.NetworkDefinitionCreationFlag.EXPLICIT_BATCH)
    )
    parser = trt.OnnxParser(network, logger)
    with open(onnx_path, "rb") as f:
        ok = parser.parse(f.read())
    if not ok:
        for i in range(parser.num_errors):
            print("PARSE ERROR:", parser.get_error(i))
        raise SystemExit("ONNX parse failed")

    config = builder.create_builder_config()
    if fp16:
        config.set_flag(trt.BuilderFlag.FP16)
        norms, pinned = keep_normalisation_fp32(network)
        if pinned:
            config.set_flag(trt.BuilderFlag.OBEY_PRECISION_CONSTRAINTS)
            print(f"  fp16, no normalisation layers (old ONNX?): {pinned} reduce / pow / sqrt layers pinned to fp32")
        else:
            print(f"  fp16, {norms} normalisation layers computing in fp32" if norms else "  fp16")
    config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 1 << 30)

    print(f"building {onnx_path} -> {engine_path} (fp16={fp16}) ...")
    t0 = time.time()
    serialized = builder.build_serialized_network(network, config)
    if serialized is None:
        raise SystemExit("engine build failed")
    buf = bytes(serialized)
    with open(engine_path, "wb") as f:
        f.write(buf)
    print(f"saved {engine_path} ({len(buf)} bytes) in {time.time() - t0:.1f}s")


if __name__ == '__main__':
    target = D / 'dust_fp16.engine'
    temp = target.with_suffix('.building')
    build(D / 'dust.onnx', temp)
    temp.replace(target)

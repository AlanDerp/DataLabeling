"""TensorRT runner extracted from the local gpu_pipeline module."""
from pathlib import Path
import tensorrt as trt


class _Engine:
    """A TensorRT engine executing on the pipeline's stream with fixed, preallocated torch buffers."""

    def __init__(self, path, buffers, stream):
        logger = trt.Logger(trt.Logger.WARNING)
        self.engine = trt.Runtime(logger).deserialize_cuda_engine(Path(path).read_bytes())
        if self.engine is None:
            raise RuntimeError(f"{path}: engine deserialisation failed (other GPU / TensorRT version?)")
        self.ctx = self.engine.create_execution_context()
        self.stream = stream
        for i in range(self.engine.num_io_tensors):
            name = self.engine.get_tensor_name(i)
            if name not in buffers:
                raise RuntimeError(f"{path}: unexpected engine tensor {name!r}")
            tensor = buffers[name]
            if self.engine.get_tensor_mode(name) == trt.TensorIOMode.INPUT:
                self.ctx.set_input_shape(name, tuple(tensor.shape))
            self.ctx.set_tensor_address(name, tensor.data_ptr())

    def run(self):
        if not self.ctx.execute_async_v3(self.stream.cuda_stream):
            raise RuntimeError("TensorRT execution failed")

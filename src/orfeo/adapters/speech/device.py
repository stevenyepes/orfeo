from orfeo.domain.audio import Device


def providers(device: Device) -> list[str]:
    # Explicit, so onnxruntime never picks TensorRT just because it is listed as available.
    match device:
        case Device.CUDA:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        case Device.CPU:
            return ["CPUExecutionProvider"]

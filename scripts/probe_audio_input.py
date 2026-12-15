"""Fresh-process input availability probe. No audio is saved or transmitted."""
import argparse
import json
import sounddevice as sd


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="")
    args = parser.parse_args()
    try:
        devices, hosts = sd.query_devices(), sd.query_hostapis()
        candidates = [i for i, d in enumerate(devices)
                      if d["max_input_channels"] > 0 and
                      f"{hosts[d['hostapi']]['name']}: {d['name']}" == args.name]
        default = int(sd.default.device[0])
        if default >= 0 and default not in candidates:
            candidates.append(default)
        for index in candidates:
            try:
                device = devices[index]
                with sd.InputStream(device=index, channels=1,
                                    samplerate=int(device["default_samplerate"]), dtype="float32"):
                    print(json.dumps({"available": True, "name": device["name"]}))
                    return
            except (sd.PortAudioError, OSError, ValueError):
                pass
    except (sd.PortAudioError, OSError, ValueError):
        pass
    print(json.dumps({"available": False}))


if __name__ == "__main__":
    main()

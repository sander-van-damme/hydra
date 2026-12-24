"""Public speech, actual Whisper, simulated independent microphone clocks."""
import argparse
import contextlib
import importlib.util
import io
import re
import subprocess
import time
from pathlib import Path

from common import emit, percentiles, rss_kib, sha256, utc, verify_public_fixture
from replay import words

RATE = 16000
JFK = ("And so my fellow Americans ask not what your country can do for you "
       "ask what you can do for your country")
LIBRI_ID = "1272-128104-0000"


def word_errors(reference, hypothesis):
    a, b = words(reference), words(hypothesis)
    previous = list(range(len(b) + 1))
    for i, wanted in enumerate(a, start=1):
        current = [i]
        for j, got in enumerate(b, start=1):
            current.append(min(current[-1] + 1, previous[j] + 1,
                               previous[j - 1] + (wanted != got)))
        previous = current
    return previous[-1], len(a)


def read_fixture(path, libri=None):
    import numpy as np
    from scipy.io import wavfile

    def decode(source):
        rate, samples = wavfile.read(source)
        if rate != RATE or samples.ndim != 1 or samples.dtype != "int16":
            raise ValueError("Expected 16 kHz mono PCM16")
        return samples.astype(np.float32) / 32768

    verify_public_fixture("jfk", path)
    first = decode(path)
    if not libri:
        return first, [(0, len(first), JFK)]
    import pyarrow.parquet as pq

    verify_public_fixture("libri", libri)
    table = pq.read_table(libri, columns=["id", "audio", "text"])
    selected = next(row for row in table.to_pylist() if row["id"] == LIBRI_ID)
    pcm = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
                          "-ar", str(RATE), "-ac", "1", "-f", "s16le", "pipe:1"],
                         input=selected["audio"]["bytes"], capture_output=True, check=True, timeout=30)
    second = np.frombuffer(pcm.stdout, dtype="<i2").astype(np.float32) / 32768
    lead = RATE // 2
    second_start = lead + len(first) + RATE // 2
    signal = np.concatenate((np.zeros(lead), first, np.zeros(RATE // 2), second))
    return signal, [(lead, lead + len(first), JFK), (second_start, len(signal), selected["text"])]


def simulate(clean, spans):
    import numpy as np
    from scipy.ndimage import shift

    rng = np.random.default_rng(42)
    n = np.arange(len(clean))
    channels, parameters = [], [(0, 0), (700, 130), (-480, -90)]
    for i, (offset, ppm) in enumerate(parameters):
        gain = np.ones(len(clean))
        for speaker, (start, end, _) in enumerate(spans):
            gain[start:end] = 0.14 if speaker == i else 0.85
        source = clean * gain
        source += 0.18 * shift(source, int((i + 1) * 67), order=0)
        observed = np.interp((n - offset) / (1 + ppm * 1e-6), n, source)
        observed += rng.normal(0, (0.024, 0.035, 0.027)[i], len(n))
        if i == 1:
            observed[len(n) * 3 // 5:len(n) * 4 // 5] = 0
        channels.append(observed)
    return channels, parameters


def alignment(reference, mic):
    import numpy as np
    from scipy import signal

    points = []
    width, radius = RATE, 1500
    for start in range(radius, len(reference) - width - radius, RATE // 2):
        leader = reference[start:start + width]
        candidate = mic[start - radius:start + width + radius]
        corr = signal.correlate(candidate, leader, mode="valid", method="fft")
        energy_sum = np.concatenate(([0.0], np.cumsum(candidate**2)))
        energy = np.sqrt((energy_sum[width:] - energy_sum[:-width]) * np.sum(leader**2) + 1e-20)
        scaled = corr / energy
        index = int(np.argmax(scaled))
        if scaled[index] > 0.19:
            points.append((start + width / 2, index - radius))
    slopes = [(b[1] - a[1]) / (b[0] - a[0])
              for i, a in enumerate(points) for b in points[i + 1:] if b[0] - a[0] > RATE]
    if not slopes:
        raise RuntimeError("Insufficient acoustic overlap to estimate linear drift")
    slope = float(np.median(slopes))
    offset = float(np.median([lag - pos * slope for pos, lag in points]))
    return offset, slope, len(points)


def mix(clean, spans, wasn_file):
    import numpy as np
    from scipy import signal

    started = time.monotonic()
    channels, params = simulate(clean, spans)
    n = np.arange(len(clean))
    aligned = [channels[0]]
    clocks = []
    for mic, (truth_delay, truth_ppm) in zip(channels[1:], params[1:]):
        delay, slope, count = alignment(channels[0], mic)
        aligned.append(np.interp(n + delay + n * slope, n, mic))
        clocks.append({"true_delay_samples": truth_delay, "delay_samples": delay,
                       "true_ppm": truth_ppm, "ppm": slope * 1e6, "windows": count,
                       "max_residual_samples_vs_truth": float(max(abs(delay - truth_delay),
                           abs(delay - truth_delay + n[-1] * (slope - truth_ppm * 1e-6))))})
    aligned = np.asarray(aligned)
    # A quiet lead-in estimates each mic's noise variance. Smooth short-time
    # weighting avoids cutting abruptly between mics. Missing streams receive zero weight.
    noise = np.mean(aligned[:, RATE // 8:RATE // 4]**2, axis=1, keepdims=True)
    windows = np.arange(0, len(n), RATE // 10)
    power = np.asarray([np.mean(aligned[:, x:x + RATE // 10]**2, axis=1) for x in windows]).T
    snr = power / np.maximum(noise, 1e-8)
    dominant = np.argmax(snr, axis=0)
    picked = aligned[dominant[np.minimum(n // (RATE // 10), len(windows) - 1)], n]
    weights = np.asarray([np.interp(n, windows + RATE // 20, np.maximum(s - 1.0, 0)) for s in snr])
    weighted = (aligned * weights).sum(axis=0) / np.maximum(weights.sum(axis=0), 1.0)
    mix_seconds = time.monotonic() - started
    started = time.monotonic()
    filtered = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "f32le",
        "-ar", str(RATE), "-ac", "1", "-i", "pipe:0", "-af", "afftdn=nr=12:nf=-35",
        "-f", "f32le", "pipe:1"], input=weighted.astype("<f4").tobytes(),
        capture_output=True, check=True, timeout=30)
    variants = dict(clean=clean, mic0=channels[0], mic1=channels[1], mic2=channels[2],
                    adaptive_selection=picked, aligned_weighted=weighted,
                    aligned_afftdn=np.frombuffer(filtered.stdout, dtype="<f4"))
    metrics = {"clocks": clocks, "simulation_and_mix_seconds": mix_seconds,
               "ffmpeg_afftdn_seconds": time.monotonic() - started}
    metrics["scale_invariant_sdr_db"] = {}
    for name, audio in variants.items():
        ref = clean[:len(audio)]
        audio = audio[:len(ref)]
        target = ref * (ref @ audio) / (ref @ ref)
        metrics["scale_invariant_sdr_db"][name] = float(10 * np.log10(
            (target @ target + 1e-15) / (np.sum((audio - target)**2) + 1e-15)))
    if wasn_file:
        try:
            spec = importlib.util.spec_from_file_location("upstream_dxcp_phat", wasn_file)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            # SciPy moved this window to scipy.signal.windows. No upstream copy is edited.
            signal.blackman = signal.windows.blackman
            dxcp = []
            started = time.monotonic()
            for mic, truth in zip(channels[1:], params[1:]):
                with contextlib.redirect_stdout(io.StringIO()):
                    algorithm = module.DXCPPhaT(Flag_DisplayResults=0)
                    outcomes = [algorithm.process_data(np.column_stack((channels[0][j:j+2048],
                                mic[j:j+2048]))) for j in range(0, len(n) - 2048 + 1, 2048)]
                dxcp.append({"true_ppm": truth[1], "last_estimate_ppm": float(outcomes[-1]["SROppm_est_out"]),
                             "last_offset_samples": float(outcomes[-1]["TimeOffsetEndSeg_est_out"]),
                             "frames": len(outcomes)})
            metrics.update(wasn=dxcp, wasn_seconds=time.monotonic() - started, wasn_sha256=sha256(wasn_file))
            metrics["wasn_status"] = "PASS"
        except (AttributeError, TypeError, ValueError) as exc:
            metrics.update(wasn_status="FAIL", wasn_error_category=type(exc).__name__,
                           wasn_detail=str(exc), wasn_sha256=sha256(wasn_file))
    return variants, metrics


def whisper_backend(args, result):
    if args.backend == "faster":
        from faster_whisper import WhisperModel

        started = time.monotonic()
        model = WhisperModel(str(args.weights.resolve()), device="cpu", compute_type="int8",
                             cpu_threads=args.threads, local_files_only=True)
        result["initialization_seconds"] = time.monotonic() - started

        def transcribe(samples):
            segments, _ = model.transcribe(samples.astype("float32"), language=args.language,
                                           beam_size=1, temperature=0, condition_on_previous_text=False)
            return " ".join(segment.text for segment in segments), {}
    else:
        import numpy as np
        from scipy.io import wavfile
        result["binary_sha256"] = sha256(args.whisper)

        def transcribe(samples):
            wave = io.BytesIO()
            wavfile.write(wave, RATE, (np.clip(samples, -1, 0.9999) * 32768).astype("<i2"))
            cmd = [str(args.whisper.resolve()), "-m", str(args.weights.resolve()), "-f", "-",
                   "-l", args.language, "-t", str(args.threads), "-nt", "-ng",
                   "-bs", "1", "-tp", "0", "-nf", "-otxt", "-of", "-"]
            if args.audio_context:
                if args.audio_context < (len(samples) + 319) // 320:
                    raise ValueError("Selected audio context cannot contain the public clip")
                cmd += ["--audio-ctx", str(args.audio_context)]
            proc = subprocess.run(cmd, input=wave.getvalue(), capture_output=True,
                                  timeout=args.timeout, check=True)
            timing = {}
            pairs = re.findall(r"whisper_print_timings:\s+(load|encode|decode|total) time =\s+([\d.]+) ms",
                               proc.stderr.decode(errors="replace"))
            timing.update({f"{key}_seconds": float(value) / 1000 for key, value in pairs})
            if __import__("sys").platform == "linux":
                import resource
                timing["peak_child_rss_kib_so_far"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
            return proc.stdout.decode().strip(), timing
    return transcribe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jfk", type=Path, required=True, help="Pinned upstream public JFK sample")
    parser.add_argument("--libri", type=Path, help="Pinned LibriSpeech parquet; enables two-reference clock simulation")
    parser.add_argument("--backend", choices=("faster", "native"), required=True)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--whisper", type=Path, help="whisper-cli binary for native runs")
    parser.add_argument("--wasn", type=Path, help="Pinned upstream dxcp_phat.py")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--audio-context", type=int, default=0,
                        help="Override native encoder audio context in 20 ms frames")
    parser.add_argument("--timeout", type=int, default=180, help="Native deadline per clip in seconds")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--language", default="en")
    args = parser.parse_args()
    if args.backend == "native" and not args.whisper:
        parser.error("--whisper is required with the native backend")
    clean, spans = read_fixture(args.jfk, args.libri)
    variants, mix_metrics = mix(clean, spans, args.wasn) if args.libri else ({"clean": clean}, {})
    weights = args.weights / "model.bin" if args.weights.is_dir() else args.weights
    result = {"id": f"asr-{args.backend}", "started_at": utc(), "seed": 42, "status": "PASS",
              "evidence": "measured-asr-simulated-microphones" if args.libri else "measured",
              "workload": "JFK and LibriSpeech two sequential speakers" if args.libri else "JFK",
              "backend": args.backend, "threads": args.threads, "language": args.language,
              "native_encoder_context_frames": args.audio_context if args.backend == "native" else None,
              "weights_sha256": sha256(weights), "jfk_sha256": sha256(args.jfk),
              "libri_sha256": sha256(args.libri) if args.libri else None,
              "processing": mix_metrics, "variants": {}}
    try:
        transcribe = whisper_backend(args, result)
        for name, samples in variants.items():
            runs = []
            for trial in range(args.repeat):
                start = time.monotonic()
                text, timing = transcribe(samples)
                elapsed = time.monotonic() - start
                errors, count = word_errors(" ".join(ref for _, _, ref in spans), text)
                runs.append({"trial": trial, "seconds": elapsed, "rtf": elapsed / (len(samples) / RATE),
                             "word_errors": errors, "reference_words": count, "wer": errors / count,
                             "has_text": bool(text), **timing})
            row = {"audio_seconds": len(samples) / RATE, "runs": runs,
                   "rtf": percentiles([run["rtf"] for run in runs])}
            if args.libri:
                per_speaker = []
                for start, end, ref in spans:
                    hypothesis, _ = transcribe(samples[start:end])
                    errors, count = word_errors(ref, hypothesis)
                    per_speaker.append({"errors": errors, "words": count, "wer": errors / count})
                row["separate_speaker_spans"] = per_speaker
            result["variants"][name] = row
        if not result["variants"]["clean"]["runs"][0]["has_text"]:
            result["status"] = "FAIL"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        result.update(status="FAIL", error_category=type(exc).__name__)
    emit(dict(result, peak_rss_python_kib=rss_kib(__import__("os").getpid()), finished_at=utc()))
    return result["status"] != "PASS"


if __name__ == "__main__":
    raise SystemExit(main())

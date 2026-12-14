# Installing RealVSR

RealVSR is a Windows app. It does not include an AI engine of its own: it uses ComfyUI, the same
one EasyAI uses. Getting started takes three steps.

## What you need

| | Minimum | Recommended |
|---|---|---|
| Windows | 10 or 11, 64-bit | |
| Graphics card | NVIDIA, 12 GB of VRAM | 16 GB or more |
| System RAM | 16 GB | 32 GB or more (longer chunks, fewer joins) |
| Disk | 11 GB for the models, plus room for work files | Fast SSD |
| ComfyUI | **0.45.0 or newer** (the RelayVSR nodes are built in) | Through EasyAI |

Long ×4 jobs need plenty of free disk space for the chunk files (several GB per minute at 4K).
They are deleted when you choose **Delete work files**, or automatically if you turn that on
in Settings.

## Step 1: ComfyUI 0.45.0 or newer

**If you use EasyAI**, you already have ComfyUI. Check its version: RealVSR shows it on first
start. If it is older than 0.45.0, run `update\update_comfyui.bat` inside the
`ComfyUI_windows_portable` folder.

**Without EasyAI**, install the
[ComfyUI Windows portable](https://github.com/comfyanonymous/ComfyUI/releases) build and unzip it
anywhere. RealVSR can start it for you.

## Step 2: RealVSR

### Option A: the ready-made app (no Python needed)

1. Download **`RealVSR-v1.0.0-win64.zip`** from the
   [Releases page](https://github.com/Garionhk/RealVSR/releases).
2. Unzip it to a folder you can write to, for example `D:\AI\RealVSR`.
   *Not* `Program Files`: RealVSR keeps its settings, queue, work files and results beside the
   `.exe`.
3. Keep `RealVSR.exe` and the `_internal` folder together, and run `RealVSR.exe`.

Windows SmartScreen may warn about an unknown app the first time. Choose **More info → Run
anyway**.

### Option B: from source

Needs [Python 3.10 or newer](https://www.python.org/downloads/). Tick **"Add python.exe to
PATH"** when you install it.

```powershell
git clone https://github.com/Garionhk/RealVSR.git
cd RealVSR
python -m pip install -r requirements.txt
python RealVSR.py
```

Or simply double-click **`RealVSR.bat`**. The first time, it installs the libraries it needs,
then opens the app without leaving a console window.

## Step 3: First start

1. RealVSR asks **"Where is EasyAI?"**, and fills in the EasyAI it found with the newest
   ComfyUI. Press **Use this EasyAI** to share its ComfyUI folder, start file and address.
   Without EasyAI, choose **Set ComfyUI up by hand** and enter your ComfyUI folder, its start
   file (for example `run_nvidia_gpu.bat`) and its address (normally `127.0.0.1:8188`).
2. RealVSR starts ComfyUI if it is not already running. The first start can take a minute.
3. The bar at the top shows whether everything is ready:
   - **"Ready · RelayVSR x2 / x4"**: you are done.
   - **"needs 0.45.0 or newer"**: update ComfyUI (step 1), then use **AI engine → Check**.
   - **"models not installed"**: press **Download models…**, tick ×2 and/or ×4, and press
     **Download**.

### The models

| Scale | Files | Size |
|---|---|---|
| ×2 | `diffusion_models/relayvsr_x2_lightx2v_int8_convrot.safetensors`<br>`vae/relayvsr_flash_vae_x2_fp32.safetensors` | about 5.3 GB |
| ×4 | `diffusion_models/relayvsr_x4_int8_convrot.safetensors`<br>`vae/relayvsr_flash_vae_x4_fp32.safetensors` | about 5.3 GB |

They come from [huggingface.co/Comfy-Org/RelayVSR](https://huggingface.co/Comfy-Org/RelayVSR).
An interrupted download continues where it stopped. You can also put the files into
`ComfyUI\models\diffusion_models` and `ComfyUI\models\vae` yourself; sub-folders are fine.
Never mix x2 and x4 files: the scale comes from the model pair.

## Updating

- **App:** download the new zip and unzip it over the old folder. Your `settings.json`,
  `queue.json`, `work\` and `output\` are kept.
- **Source:** `git pull`, then `python -m pip install -r requirements.txt`.

## Troubleshooting

| Problem | What to do |
|---|---|
| "The AI engine did not start" | Check the ComfyUI folder and start file in **File → Settings**, and press **Test now**. Try starting ComfyUI yourself once to see its error. |
| A chunk runs out of memory | RealVSR halves it and retries automatically. If it keeps happening, choose a smaller input size or ×2, or shorten the chunk length. |
| The job stopped halfway | Open the **Queue** tab and press **Start / resume**. Finished chunks are kept. |
| A join looks wrong | **Queue → Compare / check joins** lists every join. Increase the cross-fade (Upscale → Advanced) and press **Re-join**. No upscaling is repeated. |
| The app does not open | Run `RealVSR.bat` (source) from a Command Prompt to see the error, or check that `_internal` sits beside `RealVSR.exe`. |
| Very slow joining at 4K | Choose **H.264 NVENC (GPU)** as the output codec. |

## Uninstalling

Delete the RealVSR folder. To free the model space, also delete the four `relayvsr_*` files from
ComfyUI's `models` folder (EasyAI does not use them).

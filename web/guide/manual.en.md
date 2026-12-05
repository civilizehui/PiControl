# Pi Control User Guide

Updated 2026-11-21. Screenshots are illustrative; robot telemetry shown in them is historical.

## 01 · Robot overview

Connect robots, read live telemetry, manage input ownership and review motion readiness.

1. Connected robots appear first, with stable order within each group. Use Display settings at the top of the overview to choose English or Simplified Chinese and Small 90%, Standard 100% or Large 125% text. Standard is the default. Preferences apply across panels and are saved in this browser. Native logs, user action names and file paths retain their original text.
2. Use Find robots in Overview to scan the local LAN. Select the network and wait for robot IPs and actual agent IDs. Other SSH devices are listed separately because SSH alone does not confirm robot identity. Choose Add & connect, then authenticate and verify the host fingerprint. Only the current subnet (at most the current /24) is scanned; no motions or password attempts are sent.
3. Add a robot or open its connection settings. Enter its IP, SSH user and actual agent ID. The robot at 192.168.1.102 uses agent ID robot_139; the last IP octet is not the agent ID.
4. Connect using your password or a local private key. Verify the host fingerprint on first connection. Passwords are not saved in configuration or logs.
5. Wait for fresh SSH, ROS and agent status. Check battery, temperatures, pose and input ownership. Program and gamepad input are exclusive; monitoring continues in either mode.
6. Use Stand or Crouch to review and submit a task. The overview stays open after submission. System mode changes require secure physical support and an operator able to stop the robot.
7. If an old error or unresolved task blocks the panel, use the refresh-arrow icon between Connected and the three-dot menu on that robot card. It reads live telemetry, requires neutral input, a stable standing/crouched pose and complete 22-joint output for 3 seconds, and checks that the old task has ended. It never sends a motion command or restarts the controller.
8. A running task, new error, stale telemetry or missing loop-stop evidence prevents unlocking. Successfully checked old tasks are closed as failed; remaining steps never resume. Recognized short policy-switch errors clear automatically only after continuous 22-joint output and fresh telemetry recover. Persistent errors and initialization failures remain locked. Only the exact verified error is acknowledged; new errors are checked again. This does not repair the native controller.
9. Open Robot assistant at the bottom right of any panel. Prepare offline assistant downloads and verifies the ~812 MB model once. After installation it starts locally when opened; after 5 idle minutes it releases memory. Ask a question with Enter or Send, use Shift+Enter for a new line, and expand sources for instructions and screenshots. Open panel and View guide navigate only. The assistant cannot execute actions or edit robot settings. Questions remain on this computer; conversation history is held only in page memory. Local guide lookup remains available without the model.
10. Reference preload means loading data for dependent BYDMMC actions; it is separate from AMP balance or standing. Missing completion evidence does not prove a loading failure and does not by itself block actions. Explicit loading failures and controller faults are checked separately.

![01 · Robot overview](images/overview.jpg)

## 02 · Action library & key bindings

Inspect bindings and required files on the selected robot before running an action.

1. Select a connected robot with fresh status and choose Read robot inventory. Disconnected robots are excluded. With no connected robot, search and inventory are empty until you connect in Overview.
2. The gamepad diagram starts collapsed and remembers its state. Star an action to favorite it. All actions / Favorites / Recent filter the library; search applies within the selected filter. Favorites and the latest 20 submitted action IDs are saved per robot in this browser. Recent does not mean successfully completed.
3. Search by label, internal action name or key combination. Assigned and unassigned actions have independent scroll areas, each showing at most eight cards.
4. Click a card to inspect its configuration, model, reference or trajectory files. Assigned keys and existing files do not prove that a motion has been validated on hardware.
5. Read the wave warning before using hello. Its native stop changes from 12-joint LR to 20-joint AMP; this transition can produce a dimension mismatch and updateAction errors. Read the warning and confirm site conditions before executing.
6. Use Run to review a single action, or Add to sequence to insert a supported action. Missing preload-completion logs do not by themselves block actions. Explicit reference-loading failures and native controller faults remain separate checks. Action completion logs are still required. Wave recovery requires its native stop log and stable arm feedback; a missing verdict stops the sequence.
7. If wave recovery fails, stop subsequent actions and return to Robot overview. Refresh status & unlock checks the stopped state and acknowledges only the historical error. It does not replay the action or repair the LR/AMP transition.
8. Finish keyboard control, active tasks and deployments, then choose Edit key bindings in the library toolbar. A card’s Assign key or Edit key opens the same editor filtered to that action. Verify the target and original keys.
9. Change keys in the draft table. Selecting an occupied key swaps assignments; if the receiving action was unbound, the old owner becomes unbound. Clear releases a row, Undo last change reverses one step, and Undo all changes restores the opening snapshot. System combinations remain reserved.
10. Choose Review changes to compare original and new keys. Back to editor keeps the draft. Save all changes validates the complete mapping and configuration revision, backs up the original and commits once. Closing with unsaved edits offers Keep editing or Discard and close. Saving never triggers motion.
11. Changed actions show Restart required; unrelated actions remain available subject to their own conditions. The native controller reads bindings at startup, so the physical gamepad still uses the old mapping until the robot is restarted. Securely support and restart the robot, reconnect and read inventory before using new keys. Refreshing the browser alone does not reload them.
12. Use Show actions with missing files to locate missing dependencies. Add the correct matching files, then refresh the robot inventory.

![02 · Action library & key bindings](images/actions.jpg)

![Key binding editor](images/bindings-batch.jpg)

Search/undo, original/new keys, Clear and Review changes. Reboot the robot before using changed bindings.

## 03 · Keyboard & speed

The keyboard panel is inside the action library. Adjusting a gear alone never sends motion.

1. Connect the target, select program input and confirm DEFAULT, valid telemetry and sufficient battery. Select the same robot in the action library.
2. If crouched, use Stand and wait for confirmed standing. Use Prepare motion to enter policy running mode. Submitting these tasks keeps the current page open.
3. Choose movement and turning gears while keyboard control is disabled. Each control has four discrete settings: Low, Medium, High and Maximum. Each position uses a fixed input value. Defaults are movement Medium and turning High.
4. Movement scales forward/backward and strafe axes together; turning scales Q/E separately. The four forward inputs are 0.215/0.233/0.251/0.264, strafe inputs 0.393/0.396/0.399/0.402, and turn inputs 0.520/0.580/0.640/0.700. Input limits match the highest gear. These are normalized inputs, not physical speed percentages. Strafe has little room below the existing cap, so its gear differences are small. Actual speed depends on the active policy, filtering, load and floor surface. Start with Low and select a suitable gear based on the observed response.
5. Confirm that the area is clear and an operator can stop immediately, then enable the keyboard. The header shows Keyboard control enabled between service status and the clock while control is active, and hides it after stopping. Keep the page in the foreground. W/S moves forward/backward, A/D strafes, and Q/E turns. Arrow keys also control movement.
6. Release keys or press Space to return the input to neutral. Press Escape or Disable keyboard to finish. Switching workspace panels keeps keyboard control enabled and clears held directions. Focusing a text field pauses direction input. Use Stop · Esc in the header or Escape to end control. Losing focus, opening a dialog or hiding the page disables control. Neutral input does not imply instant mechanical braking.
7. Gears display 3, 6, 9 and 12 particles, with increasing speed and visibility. The maximum gear is blue-purple. The fill ends at the thumb centre. Reduced-motion preferences disable animation. These effects show the selected gear, not robot motion.

![03 · Keyboard & speed](images/keyboard.jpg)

## 04 · Action deployment

Import a matching action package, inspect the target, deploy and reload separately.

1. Prepare matching ONNX, policy YAML and reference JSON files from the same training/export pipeline. Include contract, manifest and hardware-validation notes when available. A checkpoint alone does not supply missing references.
2. Import a ZIP (maximum 200 MB) or choose a local action directory. Select the imported package and target robot, and optionally enter a display label.
3. Choose Upload & preflight. This reads the active runtime paths and checks files/interfaces without stopping the controller. Review the unused key assigned by the tool and the target files.
4. Choose Review & deploy only with the robot in its initial crouch, securely supported, and supervised. Deployment stops the controller and its launcher; active joint support can be lost. Existing actions and bindings are preserved.
5. After installation, use Reload configuration while maintaining support. The original launch command recorded in preflight is used; new actions never run automatically.
6. Wait for genuine initialization and reference-preload completion. File presence, elapsed time or a successful TensorRT build is not hardware motion validation. Refresh the action inventory before testing.
7. If the result is uncertain after disconnection, read the original result instead of submitting again. Rollback restores the recorded transaction and requires the same physical support.

![04 · Action deployment](images/deploy.jpg)

## 05 · Sequences

Build ordered tasks that wait for each supported action’s completion.

1. Choose an existing sequence or create a new one. Copy an existing sequence before changing it if you want to keep the original.
2. Insert Stand, Crouch, Wait or Prepare motion at the desired location. Add supported actions from the palette or the action library.
3. Edit wait durations and reorder steps. Wait timers begin after the previous action is confirmed complete. Steps already started are locked.
4. Save the sequence. Saving does not run it. Updates to active tasks only apply to steps that have not started, and each robot reports whether an update succeeded.
5. Select ready targets with program input, DEFAULT, valid telemetry and battery at least 25%. Choose Run on selected robots and review the task and site conditions.
6. The per-robot task record area shows only connected robots with fresh telemetry. Each group has three slots; unused slots show Waiting to add robot. Disconnecting hides the panel, reconnecting restores its records, and pagination follows the connected count.
7. Read per-robot progress and Task details. Stop remaining steps does not guarantee cancellation of the current native action. Group dispatch is not millisecond synchronization.
8. If completion is unconfirmed, investigate the task and robot state. The overview refresh can close a verified ended task without resuming it. Closing the browser does not stop robot-side tasks.

![05 · Sequences](images/sequence.jpg)

## 06 · Music

Music target selection is independent of motion target selection.

1. Select connected playback targets. Refresh files to see tracks on the first selected online robot; ensure every target has the intended file.
2. Upload WAV, FLAC, OGG, MP3 or M4A files up to 50 MB each. MP3/M4A is converted if required by the installed player. Uploading does not start playback.
3. Select the track, set volume and choose Play. Volume is sent with the audio command; moving the slider alone does not guarantee the robot volume has changed.
4. Use Pause, Resume or Stop music and read each robot’s result. Music controls work in gamepad mode as well.
5. Confirm audible output at the robot. A successful player response does not prove the speaker is audible. Stopping music does not stop robot motion. New playback uses a low buffer and persistent audio connection. Restart a legacy track with Play to use low-latency pause. Disconnecting the robot or exiting the local service stops this managed player; changing pages does not.

![06 · Music](images/music.jpg)

## 07 · Logs

Use timestamps and task details to investigate an operation before retrying.

1. Record the robot, operation and approximate time. Avoid repeatedly sending an action with an unknown outcome.
2. Select the robot and severity, then search by status, task ID or message. Check connection changes and fault events in order.
3. Return to the overview to verify fresh telemetry. SSH connectivity alone does not prove ROS or motion readiness.
4. For an action, open Task details to compare input, release, pose and completion records. A historical error acknowledgement does not delete these records.
5. Export logs as JSONL. The export contains the retained local event collection, not just the visible filter and not a full robot log backup. Native logs, paths and user-defined names are preserved as original data.
6. The page retains up to 1200 events for browsing; the local data/events.jsonl is append-only. A refresh/unlock event records the manual acknowledgement and closure of old tasks.

![07 · Logs](images/logs.jpg)

## 08 · Robot camera

On-demand 2D USB camera preview over the existing SSH connection.

1. Connect the robot in the overview, open Robot camera and select the target. Only SSH-connected robots with live status appear. Disconnection stops preview, clears old devices and removes the robot. No connections means camera controls are disabled.
2. Choose Discover cameras, then select the capture device. On a ZED-M, /dev/video0 provides images and /dev/video1 is metadata rather than a preview device.
3. Select Left / mono, Right or Stereo side by side. Independently choose 720p or 480p and 30 or 15 FPS; defaults are 720p and 30 FPS. Choose Start preview and check image dimensions and received frame rate. The rate counts distinct frames received over roughly two seconds, not repeated reads. Stop preview before changing settings.
4. Stop preview before changing device or view, then start again. Leaving the page or hiding it automatically stops preview and releases the camera.
5. After a network interruption or loss of browser requests, a short robot-side lease ends capture. Stale frames are cleared instead of being displayed as live.
6. For ZED-M, 720p requests 2560×720 stereo capture, with 1280×720 per eye. The 480p option downsamples proportionally without cropping. Mono cameras request 1280×720 or 640×480. The driver may select a lower resolution; read actual dimensions below the image. Received frame rate depends on capture, encoding and network conditions and may be lower than the target.
7. Choose Import ONNX model to select a YOLOv8 or YOLO11 object detector up to 160 MiB. Export .pt weights to ONNX with embedded NMS disabled. The imported model remains available after restarting.
8. Start the preview and select Enable detection. Each displayed frame shows its own boxes, class labels and scores. The Confidence slider filters the results. Local CPU inference limits the displayed frame rate. Disable detection to restore the regular preview. Camera latency cannot replace an on-site operator.
9. Head control: stand the robot steadily in Program mode, stop keyboard and other actions, and clear the head area. Check the site condition and choose Enable head control. Drag yaw or pitch; yaw is limited to ±80°, pitch to ±45°, and target slew to 8°/s with acceleration limiting. The full-width preview is preserved; yaw and pitch controls sit side by side below it. The thin marker follows the selected target, while the solid thumb and measured angle follow joint feedback, without jumping ahead to the target. Centre slowly sets a zero target while the thumb continues following the measured position. Stop, leaving this page, losing window focus or telemetry loss ends control without automatically centring. The local model limits yaw to about ±81.9°, so 90° is not enabled.

![08 · Robot camera](images/camera-settings.png)

## 09 · Remote development

Use an embedded remote IDE over an independent SSH connection.

1. Add a device profile in Overview, then choose Remote development. A robot monitoring connection is not required. Choose an existing remote folder and authenticate with a password, local private key or SSH Agent. Verify the host fingerprint.
2. On first use, explicitly select installation. The included code-server archive is uploaded over SSH and SHA256 checked in the remote user directory, without sudo. Reserve at least 2 GB plus your projects. Remote Linux x86_64 / ARM64 and Python 3.8+ are supported, subject to code-server system-library requirements.
3. Edit files, search, use multiple terminals, Git, tasks, extensions and debugging inside the panel. Language support requires compatible extensions and the corresponding remote toolchain. Trust only projects you recognize.
4. SSH port forwarding supports up to eight remote loopback TCP ports and binds local random ports on 127.0.0.1. Switching panel pages preserves the workspace. Stopping development or the local service ends its terminals and tasks: save first. Closing all panel pages releases the environment after 30 minutes; an SSH heartbeat loss starts remote cleanup within 45 seconds.
5. This uses code-server and Open VSX, not a fully compatible Microsoft Remote-SSH implementation. Proprietary extensions, some browser shortcuts, desktop integrations and SSH Config/ProxyJump differ. Commands run with your SSH user permissions; the panel does not automatically issue robot commands.

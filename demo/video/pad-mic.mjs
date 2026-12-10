// Pads the spoken questions with silence (1.5 s before, 6 s after) so the fake microphone starts quietly.
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
for (const { id } of JSON.parse(readFileSync('mic.json', 'utf8'))) {
  execFileSync('ffmpeg', ['-loglevel', 'error', '-y', '-f', 'lavfi', '-t', '1.5', '-i', 'anullsrc=r=48000:cl=mono',
    '-i', `out/mic/${id}.wav`, '-f', 'lavfi', '-t', '6', '-i', 'anullsrc=r=48000:cl=mono', '-filter_complex',
    '[1]aresample=48000[v];[0][v][2]concat=n=3:v=0:a=1', '-c:a', 'pcm_s16le', `out/mic/${id}-padded.wav`])
}

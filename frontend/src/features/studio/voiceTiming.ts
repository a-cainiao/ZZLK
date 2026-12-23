// Mirror the final WAV bed. Python rounds ties to the nearest even sample.
export const speechRate = 22050

function samples(seconds: number) {
  const value = seconds * speechRate
  const lower = Math.floor(value)
  return value - lower === .5 && lower % 2 === 0 ? lower : Math.round(value)
}

export function voiceWindows(sequence: ReadonlyArray<{duration:number}>) {
  let end = 0
  return sequence.map(row => {
    const start = end
    end = Math.round((start + row.duration) * 1e6) / 1e6
    const frames = samples(end) - samples(start)
    return (contentSeconds: number) => samples(contentSeconds) <= frames
  })
}

// Optional interoperability check. Uses the JDK file reader and no audio device.
import java.nio.file.Files;
import java.nio.file.Path;
import javax.sound.midi.MetaMessage;
import javax.sound.midi.MidiEvent;
import javax.sound.midi.MidiSystem;
import javax.sound.midi.Sequence;
import javax.sound.midi.ShortMessage;
import javax.sound.midi.Track;

class CheckMidi {
    private static void require(boolean valid, String message) {
        if (!valid) throw new AssertionError(message);
    }

    private static void verify(Path path, int bpm) throws Exception {
        require(MidiSystem.getMidiFileFormat(path.toFile()).getType() == 0, "file type");
        Sequence song = MidiSystem.getSequence(path.toFile());
        require(song.getDivisionType() == Sequence.PPQ && song.getResolution() == 960, "clock");
        require(song.getTracks().length == 1, "track count");
        Track track = song.getTracks()[0];
        require(track.size() == 10 && track.get(0).getTick() == 0, "event count or start");
        MetaMessage tempo = (MetaMessage)track.get(0).getMessage();
        byte[] values = tempo.getData();
        int micros = ((values[0] & 255) << 16) | ((values[1] & 255) << 8) | (values[2] & 255);
        require(tempo.getType() == 0x51 && micros == Math.round(60_000_000.0 / bpm), "tempo");
        int[] keys = {57, 60, 64, 67};
        int[] frames = {0, 6, 6, 9, 10, 14, 16, 19};
        for (int i = 0; i < frames.length; ++i) {
            MidiEvent event = track.get(i + 1);
            ShortMessage msg = (ShortMessage)event.getMessage();
            boolean attack = i % 2 == 0;
            require(msg.getStatus() == (attack ? 0x90 : 0x80), "message order");
            require(msg.getData1() == keys[i / 2] && msg.getData2() == (attack ? 96 : 0), "key or velocity");
            // The fixture has exactly eight non-overlapping analysis frames per second.
            long tick = Math.round(frames[i] * 120_000_000.0 / micros);
            require(event.getTick() == tick, "time of event " + i);
        }
        MetaMessage end = (MetaMessage)track.get(9).getMessage();
        require(end.getType() == 0x2f && track.get(9).getTick() == track.get(8).getTick(), "end of track");
        require(Math.abs(song.getMicrosecondLength() - 2_375_000L) <= micros / 1920 + 1, "duration");
        System.out.printf("%d BPM, four notes, %d ticks, %d us%n",
                          bpm, song.getTickLength(), song.getMicrosecondLength());
    }

    public static void main(String[] args) throws Exception {
        Path dir = Files.createTempDirectory("sweepglass MIDI ");
        dir.toFile().deleteOnExit();
        for (int bpm : new int[]{20, 120, 137, 300}) {
            Path path = dir.resolve(bpm + ".mid");
            path.toFile().deleteOnExit();
            Process cli = new ProcessBuilder(args[0], "examples/melody.wav", "--fft", "2048",
                    "--hop", "2048", "--pitch-low", "100", "--pitch-high", "600", "--a4-hz", "442",
                    "--note-min", "2", "--note-gap", "1", "--midi", path.toString(), "--midi-bpm",
                    Integer.toString(bpm), "--quiet").inheritIO().start();
            require(cli.waitFor() == 0, "analysis failed");
            verify(path, bpm);
        }
    }
}

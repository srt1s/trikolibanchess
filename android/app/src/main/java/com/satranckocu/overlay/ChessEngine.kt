package com.satranckocu.overlay

import android.content.Context
import java.io.BufferedReader
import java.io.BufferedWriter
import java.io.File
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

data class AndroidEngineLine(
    val multipv: Int,
    val uciMove: String,
    val scoreCp: Int?,
    val mateIn: Int?,
    val depth: Int,
    val pv: List<String>
) {
    fun normalizedCp(): Int {
        if (mateIn != null) {
            val sign = if (mateIn > 0) 1 else -1
            return sign * (10000 - minOf(99, kotlin.math.abs(mateIn)) * 10)
        }
        return scoreCp ?: 0
    }

    fun displayEval(): String {
        if (mateIn != null) {
            val prefix = if (mateIn > 0) "+" else "-"
            return "${prefix}M${kotlin.math.abs(mateIn)}"
        }
        val cp = scoreCp ?: return "0.0"
        val v = cp / 100.0
        return if (kotlin.math.abs(v) < 0.05) "0.0" else String.format("%+.1f", v)
    }
}

data class AndroidAnalysisResult(
    val fen: String,
    val lines: List<AndroidEngineLine>,
    val threatUci: String? = null,
    val isFinal: Boolean = false
)

/**
 * Persistent Stockfish UCI runner using nativeLibraryDir/libstockfish.so.
 */
class AndroidStockfishEngine(
    private val context: Context,
    private val onResult: (AndroidAnalysisResult) -> Unit,
    private val onError: (String) -> Unit
) {
    private var process: Process? = null
    private var writer: BufferedWriter? = null
    private var reader: BufferedReader? = null
    private var workerThread: Thread? = null

    private val queue = LinkedBlockingQueue<AnalysisReq>()
    private val running = AtomicBoolean(false)
    private val cancelCurrent = AtomicBoolean(false)
    private val searching = AtomicBoolean(false)
    private val latestReqId = AtomicInteger(0)

    private data class AnalysisReq(
        val id: Int,
        val fen: String,
        val movetimeMs: Int,
        val multipv: Int,
        val checkThreat: Boolean
    )

    fun start(): Boolean {
        val sfFile = findStockfishBinary()
        if (sfFile == null) {
            onError("Stockfish binary bulunamadı (jniLibs/arm64-v8a/libstockfish.so ekleyin).")
            return false
        }
        return try {
            val pb = ProcessBuilder(sfFile.absolutePath)
            pb.redirectErrorStream(true)
            val proc = pb.start()
            process = proc
            writer = BufferedWriter(OutputStreamWriter(proc.outputStream))
            reader = BufferedReader(InputStreamReader(proc.inputStream))

            send("uci")
            if (!waitFor("uciok")) {
                onError("Stockfish UCI yanıt vermedi.")
                stop()
                return false
            }
            send("setoption name Threads value 2")
            send("setoption name Hash value 64")
            send("isready")
            waitFor("readyok")

            running.set(true)
            workerThread = Thread({ workerLoop() }, "AndroidStockfish").apply {
                isDaemon = true
                start()
            }
            true
        } catch (e: Exception) {
            onError("Stockfish başlatılamadı: ${e.message}")
            false
        }
    }

    private fun findStockfishBinary(): File? {
        val nativeLib = File(context.applicationInfo.nativeLibraryDir, "libstockfish.so")
        if (nativeLib.exists() && nativeLib.canExecute()) return nativeLib
        val filesBin = File(context.filesDir, "stockfish")
        if (filesBin.exists() && filesBin.canExecute()) return filesBin
        return null
    }

    fun analyze(fen: String, movetimeMs: Int = 650, multipv: Int = 3, checkThreat: Boolean = true) {
        val id = latestReqId.incrementAndGet()
        cancelCurrent.set(true)
        if (searching.get()) send("stop")
        queue.clear()
        queue.offer(AnalysisReq(id, fen, movetimeMs.coerceAtLeast(150), multipv.coerceIn(1, 4), checkThreat))
    }

    fun stop() {
        running.set(false)
        cancelCurrent.set(true)
        if (searching.get()) send("stop")
        send("quit")
        queue.offer(AnalysisReq(-1, "", 0, 1, false))
        try {
            process?.destroy()
        } catch (_: Exception) {
        }
        process = null
    }

    @Synchronized
    private fun send(cmd: String) {
        try {
            writer?.write(cmd)
            writer?.newLine()
            writer?.flush()
        } catch (_: Exception) {
        }
    }

    private fun waitFor(token: String): Boolean {
        val r = reader ?: return false
        val deadline = System.currentTimeMillis() + 5000L
        while (System.currentTimeMillis() < deadline) {
            val line = r.readLine() ?: return false
            if (line.trim() == token) return true
        }
        return false
    }

    private fun workerLoop() {
        while (running.get()) {
            val req = queue.take()
            if (!running.get() || req.id < 0) break
            if (req.id != latestReqId.get()) continue
            cancelCurrent.set(false)
            runAnalysis(req)
        }
    }

    private fun runAnalysis(req: AnalysisReq) {
        val r = reader ?: return
        val board = ChessBoard()
        if (!board.loadFen(req.fen)) return
        val legal = board.legalMoves()
        if (legal.isEmpty()) {
            onResult(AndroidAnalysisResult(req.fen, emptyList(), isFinal = true))
            return
        }

        val effPv = minOf(req.multipv, legal.size)
        val turnSign = if (board.turn == PieceColor.WHITE) 1 else -1

        send("setoption name MultiPV value $effPv")
        send("position fen ${req.fen}")
        if (cancelCurrent.get() || req.id != latestReqId.get()) return
        searching.set(true)
        send("go movetime ${req.movetimeMs}")

        val byPv = HashMap<Int, AndroidEngineLine>()
        var lastEmit = 0L

        while (running.get()) {
            val raw = r.readLine() ?: break
            val text = raw.trim()
            if (text.startsWith("bestmove")) break
            if (!text.startsWith("info ") || " lowerbound " in text || " upperbound " in text) continue

            val pvMatch = PV_RE.find(text) ?: continue
            val scoreMatch = SCORE_RE.find(text) ?: continue
            val tokens = pvMatch.groupValues[1].split(Regex("\\s+")).filter { it.isNotEmpty() }
            if (tokens.isEmpty()) continue

            val pvIdx = MULTIPV_RE.find(text)?.groupValues?.get(1)?.toIntOrNull() ?: 1
            val depth = DEPTH_RE.find(text)?.groupValues?.get(1)?.toIntOrNull() ?: 0
            val kind = scoreMatch.groupValues[1]
            val rawVal = scoreMatch.groupValues[2].toInt() * turnSign

            byPv[pvIdx] = AndroidEngineLine(
                multipv = pvIdx,
                uciMove = tokens[0],
                scoreCp = if (kind == "cp") rawVal else null,
                mateIn = if (kind == "mate") rawVal else null,
                depth = depth,
                pv = tokens
            )

            val now = System.currentTimeMillis()
            if (!cancelCurrent.get() && req.id == latestReqId.get() && now - lastEmit > 180L && byPv.containsKey(1)) {
                lastEmit = now
                val ordered = byPv.keys.sorted().mapNotNull { byPv[it] }
                onResult(AndroidAnalysisResult(req.fen, ordered, isFinal = false))
            }
        }
        searching.set(false)
        if (cancelCurrent.get() || req.id != latestReqId.get()) return

        val ordered = byPv.keys.sorted().mapNotNull { byPv[it] }
        var threatUci: String? = null
        if (req.checkThreat && ordered.isNotEmpty() && !board.isInCheck()) {
            threatUci = detectThreat(board)
        }
        if (cancelCurrent.get() || req.id != latestReqId.get()) return
        onResult(AndroidAnalysisResult(req.fen, ordered, threatUci = threatUci, isFinal = true))
    }

    private fun detectThreat(board: ChessBoard): String? {
        val r = reader ?: return null
        val flipped = board.copy()
        flipped.turn = flipped.turn.opposite()
        flipped.epSquare = -1
        if (flipped.legalMoves().isEmpty()) return null

        send("setoption name MultiPV value 1")
        send("position fen ${flipped.toFen()}")
        if (cancelCurrent.get()) return null
        searching.set(true)
        send("go movetime 140")

        var best: String? = null
        while (running.get()) {
            val line = r.readLine()?.trim() ?: break
            if (line.startsWith("bestmove")) {
                val parts = line.split(Regex("\\s+"))
                if (parts.size >= 2 && parts[1] != "(none)") best = parts[1]
                break
            }
        }
        searching.set(false)
        return if (cancelCurrent.get()) null else best
    }

    companion object {
        private val SCORE_RE = Regex("""\bscore\s+(cp|mate)\s+(-?\d+)""")
        private val MULTIPV_RE = Regex("""\bmultipv\s+(\d+)""")
        private val DEPTH_RE = Regex("""\bdepth\s+(\d+)""")
        private val PV_RE = Regex("""\bpv\s+(.+)$""")
    }
}

package com.satranckocu.overlay

import kotlin.math.abs

enum class PieceType(val symbol: Char, val trName: String, val trAcc: String, val value: Int) {
    PAWN('P', "Piyon", "piyonu", 1),
    KNIGHT('N', "At", "atı", 3),
    BISHOP('B', "Fil", "fili", 3),
    ROOK('R', "Kale", "kaleyi", 5),
    QUEEN('Q', "Vezir", "veziri", 9),
    KING('K', "Şah", "şahı", 100)
}

enum class PieceColor {
    WHITE, BLACK;
    fun opposite(): PieceColor = if (this == WHITE) BLACK else WHITE
}

data class Piece(val type: PieceType, val color: PieceColor) {
    fun unicode(): String = when (color to type) {
        PieceColor.WHITE to PieceType.KING -> "♔"
        PieceColor.WHITE to PieceType.QUEEN -> "♕"
        PieceColor.WHITE to PieceType.ROOK -> "♖"
        PieceColor.WHITE to PieceType.BISHOP -> "♗"
        PieceColor.WHITE to PieceType.KNIGHT -> "♘"
        PieceColor.WHITE to PieceType.PAWN -> "♙"
        PieceColor.BLACK to PieceType.KING -> "♚"
        PieceColor.BLACK to PieceType.QUEEN -> "♛"
        PieceColor.BLACK to PieceType.ROOK -> "♜"
        PieceColor.BLACK to PieceType.BISHOP -> "♝"
        PieceColor.BLACK to PieceType.KNIGHT -> "♞"
        else -> "♟"
    }
}

data class ChessMove(
    val from: Int,
    val to: Int,
    val promotion: PieceType? = null
) {
    fun toUci(): String {
        val f = squareName(from)
        val t = squareName(to)
        val p = when (promotion) {
            PieceType.QUEEN -> "q"
            PieceType.ROOK -> "r"
            PieceType.BISHOP -> "b"
            PieceType.KNIGHT -> "n"
            else -> ""
        }
        return "$f$t$p"
    }

    companion object {
        fun fromUci(uci: String): ChessMove? {
            if (uci.length < 4) return null
            val f = parseSquare(uci.substring(0, 2)) ?: return null
            val t = parseSquare(uci.substring(2, 4)) ?: return null
            val promo = if (uci.length >= 5) when (uci[4].lowercaseChar()) {
                'q' -> PieceType.QUEEN
                'r' -> PieceType.ROOK
                'b' -> PieceType.BISHOP
                'n' -> PieceType.KNIGHT
                else -> null
            } else null
            return ChessMove(f, t, promo)
        }
    }
}

fun sqFile(sq: Int): Int = sq and 7
fun sqRank(sq: Int): Int = sq ushr 3
fun makeSq(file: Int, rank: Int): Int = (rank shl 3) or file
fun squareName(sq: Int): String = "${('a' + sqFile(sq))}${sqRank(sq) + 1}"

fun parseSquare(name: String): Int? {
    if (name.length != 2) return null
    val f = name[0] - 'a'
    val r = name[1] - '1'
    if (f !in 0..7 || r !in 0..7) return null
    return makeSq(f, r)
}

/**
 * Pure Kotlin chess board representation with full legal move generation,
 * SAN formatting, FEN serialization, and affected-square computation.
 */
class ChessBoard {
    val squares = arrayOfNulls<Piece>(64)
    var turn: PieceColor = PieceColor.WHITE
    var castlingRights: Int = 0b1111 // WK=1, WQ=2, BK=4, BQ=8
    var epSquare: Int = -1
    var halfmoveClock: Int = 0
    var fullmoveNumber: Int = 1

    private data class UndoState(
        val captured: Piece?,
        val castling: Int,
        val ep: Int,
        val halfmove: Int,
        val fullmove: Int,
        val move: ChessMove
    )

    private val history = ArrayList<UndoState>()

    init {
        loadFen(START_FEN)
    }

    fun copy(): ChessBoard {
        val b = ChessBoard()
        for (i in 0..63) b.squares[i] = squares[i]
        b.turn = turn
        b.castlingRights = castlingRights
        b.epSquare = epSquare
        b.halfmoveClock = halfmoveClock
        b.fullmoveNumber = fullmoveNumber
        return b
    }

    fun ply(): Int = history.size

    fun lastMove(): ChessMove? = history.lastOrNull()?.move

    fun loadFen(fen: String): Boolean {
        val parts = fen.trim().split(Regex("\\s+"))
        if (parts.size < 4) return false
        val ranks = parts[0].split("/")
        if (ranks.size != 8) return false

        squares.fill(null)
        for (rIdx in 0..7) {
            val rank = 7 - rIdx
            var file = 0
            for (ch in ranks[rIdx]) {
                if (ch.isDigit()) {
                    file += ch.digitToInt()
                } else {
                    if (file > 7) return false
                    val color = if (ch.isUpperCase()) PieceColor.WHITE else PieceColor.BLACK
                    val type = when (ch.uppercaseChar()) {
                        'P' -> PieceType.PAWN
                        'N' -> PieceType.KNIGHT
                        'B' -> PieceType.BISHOP
                        'R' -> PieceType.ROOK
                        'Q' -> PieceType.QUEEN
                        'K' -> PieceType.KING
                        else -> return false
                    }
                    squares[makeSq(file, rank)] = Piece(type, color)
                    file++
                }
            }
            if (file != 8) return false
        }

        turn = if (parts[1] == "b") PieceColor.BLACK else PieceColor.WHITE
        castlingRights = 0
        if ('K' in parts[2]) castlingRights = castlingRights or 1
        if ('Q' in parts[2]) castlingRights = castlingRights or 2
        if ('k' in parts[2]) castlingRights = castlingRights or 4
        if ('q' in parts[2]) castlingRights = castlingRights or 8
        epSquare = if (parts[3] == "-") -1 else (parseSquare(parts[3]) ?: -1)
        halfmoveClock = parts.getOrNull(4)?.toIntOrNull() ?: 0
        fullmoveNumber = parts.getOrNull(5)?.toIntOrNull() ?: 1
        history.clear()
        return true
    }

    fun toFen(): String {
        val sb = StringBuilder()
        for (rank in 7 downTo 0) {
            var empty = 0
            for (file in 0..7) {
                val p = squares[makeSq(file, rank)]
                if (p == null) {
                    empty++
                } else {
                    if (empty > 0) {
                        sb.append(empty)
                        empty = 0
                    }
                    val c = p.type.symbol
                    sb.append(if (p.color == PieceColor.WHITE) c else c.lowercaseChar())
                }
            }
            if (empty > 0) sb.append(empty)
            if (rank > 0) sb.append('/')
        }
        sb.append(' ').append(if (turn == PieceColor.WHITE) 'w' else 'b').append(' ')
        val cr = buildString {
            if ((castlingRights and 1) != 0) append('K')
            if ((castlingRights and 2) != 0) append('Q')
            if ((castlingRights and 4) != 0) append('k')
            if ((castlingRights and 8) != 0) append('q')
        }
        sb.append(cr.ifEmpty { "-" }).append(' ')
        sb.append(if (epSquare >= 0) squareName(epSquare) else "-").append(' ')
        sb.append(halfmoveClock).append(' ').append(fullmoveNumber)
        return sb.toString()
    }

    fun kingSquare(color: PieceColor): Int {
        for (i in 0..63) {
            val p = squares[i]
            if (p != null && p.color == color && p.type == PieceType.KING) return i
        }
        return -1
    }

    fun isSquareAttackedBy(sq: Int, attacker: PieceColor): Boolean {
        val f = sqFile(sq)
        val r = sqRank(sq)

        // Pawn attacks
        val pawnDir = if (attacker == PieceColor.WHITE) -1 else 1
        val pr = r + pawnDir
        if (pr in 0..7) {
            for (df in intArrayOf(-1, 1)) {
                val pf = f + df
                if (pf in 0..7) {
                    val p = squares[makeSq(pf, pr)]
                    if (p != null && p.color == attacker && p.type == PieceType.PAWN) return true
                }
            }
        }

        // Knight attacks
        for ((df, dr) in KNIGHT_OFFSETS) {
            val nf = f + df
            val nr = r + dr
            if (nf in 0..7 && nr in 0..7) {
                val p = squares[makeSq(nf, nr)]
                if (p != null && p.color == attacker && p.type == PieceType.KNIGHT) return true
            }
        }

        // King attacks
        for (df in -1..1) {
            for (dr in -1..1) {
                if (df == 0 && dr == 0) continue
                val kf = f + df
                val kr = r + dr
                if (kf in 0..7 && kr in 0..7) {
                    val p = squares[makeSq(kf, kr)]
                    if (p != null && p.color == attacker && p.type == PieceType.KING) return true
                }
            }
        }

        // Sliding orthogonal (Rook / Queen)
        for ((df, dr) in ORTHO_DIRS) {
            var cf = f + df
            var cr = r + dr
            while (cf in 0..7 && cr in 0..7) {
                val p = squares[makeSq(cf, cr)]
                if (p != null) {
                    if (p.color == attacker && (p.type == PieceType.ROOK || p.type == PieceType.QUEEN)) {
                        return true
                    }
                    break
                }
                cf += df
                cr += dr
            }
        }

        // Sliding diagonal (Bishop / Queen)
        for ((df, dr) in DIAG_DIRS) {
            var cf = f + df
            var cr = r + dr
            while (cf in 0..7 && cr in 0..7) {
                val p = squares[makeSq(cf, cr)]
                if (p != null) {
                    if (p.color == attacker && (p.type == PieceType.BISHOP || p.type == PieceType.QUEEN)) {
                        return true
                    }
                    break
                }
                cf += df
                cr += dr
            }
        }

        return false
    }

    fun isInCheck(color: PieceColor = turn): Boolean {
        val k = kingSquare(color)
        return k >= 0 && isSquareAttackedBy(k, color.opposite())
    }

    fun legalMoves(): List<ChessMove> {
        val pseudo = generatePseudoLegalMoves()
        val legal = ArrayList<ChessMove>(pseudo.size)
        val mover = turn
        for (mv in pseudo) {
            pushUnchecked(mv)
            if (!isInCheck(mover)) {
                legal.add(mv)
            }
            pop()
        }
        return legal
    }

    fun push(move: ChessMove): Boolean {
        if (legalMoves().none { it == move }) return false
        pushUnchecked(move)
        return true
    }

    fun pop(): Boolean {
        val st = history.removeLastOrNull() ?: return false
        val mv = st.move
        val movedPiece = squares[mv.to] ?: return false
        val mover = turn.opposite()
        turn = mover
        castlingRights = st.castling
        epSquare = st.ep
        halfmoveClock = st.halfmove
        fullmoveNumber = st.fullmove

        val restoredPiece = if (mv.promotion != null) Piece(PieceType.PAWN, mover) else movedPiece
        squares[mv.from] = restoredPiece
        squares[mv.to] = st.captured

        if (movedPiece.type == PieceType.PAWN && mv.to == st.ep && st.captured == null) {
            // Restore en-passant captured pawn
            val capSq = makeSq(sqFile(mv.to), sqRank(mv.from))
            squares[mv.to] = null
            squares[capSq] = Piece(PieceType.PAWN, mover.opposite())
        } else if (movedPiece.type == PieceType.KING && abs(sqFile(mv.to) - sqFile(mv.from)) == 2) {
            val rank = sqRank(mv.from)
            if (sqFile(mv.to) == 6) {
                squares[makeSq(7, rank)] = squares[makeSq(5, rank)]
                squares[makeSq(5, rank)] = null
            } else {
                squares[makeSq(0, rank)] = squares[makeSq(3, rank)]
                squares[makeSq(3, rank)] = null
            }
        }
        return true
    }

    fun affectedSquares(move: ChessMove): Set<Int> {
        val set = HashSet<Int>(4)
        set.add(move.from)
        set.add(move.to)
        val p = squares[move.from] ?: return set
        if (p.type == PieceType.PAWN && move.to == epSquare) {
            set.add(makeSq(sqFile(move.to), sqRank(move.from)))
        } else if (p.type == PieceType.KING && abs(sqFile(move.to) - sqFile(move.from)) == 2) {
            val r = sqRank(move.from)
            if (sqFile(move.to) == 6) {
                set.add(makeSq(7, r))
                set.add(makeSq(5, r))
            } else {
                set.add(makeSq(0, r))
                set.add(makeSq(3, r))
            }
        }
        return set
    }

    fun givesCheck(move: ChessMove): Boolean {
        pushUnchecked(move)
        val chk = isInCheck(turn)
        pop()
        return chk
    }

    fun san(move: ChessMove): String {
        val p = squares[move.from] ?: return move.toUci()
        if (p.type == PieceType.KING && abs(sqFile(move.to) - sqFile(move.from)) == 2) {
            val base = if (sqFile(move.to) == 6) "O-O" else "O-O-O"
            pushUnchecked(move)
            val suffix = when {
                isInCheck() && legalMoves().isEmpty() -> "#"
                isInCheck() -> "+"
                else -> ""
            }
            pop()
            return base + suffix
        }

        val isEp = p.type == PieceType.PAWN && move.to == epSquare
        val isCapture = squares[move.to] != null || isEp
        val sb = StringBuilder()

        if (p.type == PieceType.PAWN) {
            if (isCapture) {
                sb.append('a' + sqFile(move.from)).append('x')
            }
            sb.append(squareName(move.to))
            if (move.promotion != null) {
                sb.append('=').append(move.promotion.symbol)
            }
        } else {
            sb.append(p.type.symbol)
            val sameType = legalMoves().filter {
                it.to == move.to && it.from != move.from && squares[it.from]?.type == p.type
            }
            if (sameType.isNotEmpty()) {
                val shareFile = sameType.any { sqFile(it.from) == sqFile(move.from) }
                val shareRank = sameType.any { sqRank(it.from) == sqRank(move.from) }
                if (!shareFile) sb.append('a' + sqFile(move.from))
                else if (!shareRank) sb.append('1' + sqRank(move.from))
                else sb.append(squareName(move.from))
            }
            if (isCapture) sb.append('x')
            sb.append(squareName(move.to))
        }

        pushUnchecked(move)
        if (isInCheck()) {
            sb.append(if (legalMoves().isEmpty()) "#" else "+")
        }
        pop()
        return sb.toString()
    }

    private fun pushUnchecked(mv: ChessMove) {
        val moved = squares[mv.from]!!
        val captured = squares[mv.to]
        history.add(
            UndoState(
                captured = captured,
                castling = castlingRights,
                ep = epSquare,
                halfmove = halfmoveClock,
                fullmove = fullmoveNumber,
                move = mv
            )
        )

        val isEp = moved.type == PieceType.PAWN && mv.to == epSquare
        if (isEp) {
            val capSq = makeSq(sqFile(mv.to), sqRank(mv.from))
            squares[capSq] = null
        }

        squares[mv.to] = if (mv.promotion != null) Piece(mv.promotion, turn) else moved
        squares[mv.from] = null

        if (moved.type == PieceType.KING && abs(sqFile(mv.to) - sqFile(mv.from)) == 2) {
            val rank = sqRank(mv.from)
            if (sqFile(mv.to) == 6) {
                squares[makeSq(5, rank)] = squares[makeSq(7, rank)]
                squares[makeSq(7, rank)] = null
            } else {
                squares[makeSq(3, rank)] = squares[makeSq(0, rank)]
                squares[makeSq(0, rank)] = null
            }
        }

        // Update castling rights
        castlingRights = castlingRights and CASTLING_MASK[mv.from] and CASTLING_MASK[mv.to]

        // En-passant square
        epSquare = if (moved.type == PieceType.PAWN && abs(sqRank(mv.to) - sqRank(mv.from)) == 2) {
            makeSq(sqFile(mv.from), (sqRank(mv.from) + sqRank(mv.to)) / 2)
        } else {
            -1
        }

        halfmoveClock = if (moved.type == PieceType.PAWN || captured != null || isEp) 0 else halfmoveClock + 1
        if (turn == PieceColor.BLACK) fullmoveNumber++
        turn = turn.opposite()
    }

    private fun generatePseudoLegalMoves(): List<ChessMove> {
        val list = ArrayList<ChessMove>(48)
        val us = turn
        val them = us.opposite()

        for (sq in 0..63) {
            val p = squares[sq] ?: continue
            if (p.color != us) continue
            val f = sqFile(sq)
            val r = sqRank(sq)

            when (p.type) {
                PieceType.PAWN -> {
                    val dir = if (us == PieceColor.WHITE) 1 else -1
                    val startRank = if (us == PieceColor.WHITE) 1 else 6
                    val promoRank = if (us == PieceColor.WHITE) 7 else 0
                    val nr = r + dir
                    if (nr in 0..7) {
                        val one = makeSq(f, nr)
                        if (squares[one] == null) {
                            addPawnMove(list, sq, one, nr == promoRank)
                            if (r == startRank) {
                                val two = makeSq(f, r + dir * 2)
                                if (squares[two] == null) list.add(ChessMove(sq, two))
                            }
                        }
                        for (df in intArrayOf(-1, 1)) {
                            val nf = f + df
                            if (nf in 0..7) {
                                val cap = makeSq(nf, nr)
                                if (squares[cap]?.color == them || cap == epSquare) {
                                    addPawnMove(list, sq, cap, nr == promoRank)
                                }
                            }
                        }
                    }
                }
                PieceType.KNIGHT -> {
                    for ((df, dr) in KNIGHT_OFFSETS) {
                        val nf = f + df
                        val nr = r + dr
                        if (nf in 0..7 && nr in 0..7) {
                            val to = makeSq(nf, nr)
                            if (squares[to]?.color != us) list.add(ChessMove(sq, to))
                        }
                    }
                }
                PieceType.BISHOP -> addSliding(list, sq, f, r, us, DIAG_DIRS)
                PieceType.ROOK -> addSliding(list, sq, f, r, us, ORTHO_DIRS)
                PieceType.QUEEN -> {
                    addSliding(list, sq, f, r, us, DIAG_DIRS)
                    addSliding(list, sq, f, r, us, ORTHO_DIRS)
                }
                PieceType.KING -> {
                    for (df in -1..1) {
                        for (dr in -1..1) {
                            if (df == 0 && dr == 0) continue
                            val nf = f + df
                            val nr = r + dr
                            if (nf in 0..7 && nr in 0..7) {
                                val to = makeSq(nf, nr)
                                if (squares[to]?.color != us) list.add(ChessMove(sq, to))
                            }
                        }
                    }
                    if (!isInCheck(us)) {
                        val baseRank = if (us == PieceColor.WHITE) 0 else 7
                        val ksBit = if (us == PieceColor.WHITE) 1 else 4
                        val qsBit = if (us == PieceColor.WHITE) 2 else 8
                        if ((castlingRights and ksBit) != 0 &&
                            squares[makeSq(5, baseRank)] == null &&
                            squares[makeSq(6, baseRank)] == null &&
                            !isSquareAttackedBy(makeSq(5, baseRank), them) &&
                            !isSquareAttackedBy(makeSq(6, baseRank), them)
                        ) {
                            list.add(ChessMove(sq, makeSq(6, baseRank)))
                        }
                        if ((castlingRights and qsBit) != 0 &&
                            squares[makeSq(1, baseRank)] == null &&
                            squares[makeSq(2, baseRank)] == null &&
                            squares[makeSq(3, baseRank)] == null &&
                            !isSquareAttackedBy(makeSq(3, baseRank), them) &&
                            !isSquareAttackedBy(makeSq(2, baseRank), them)
                        ) {
                            list.add(ChessMove(sq, makeSq(2, baseRank)))
                        }
                    }
                }
            }
        }
        return list
    }

    private fun addPawnMove(list: MutableList<ChessMove>, from: Int, to: Int, promo: Boolean) {
        if (promo) {
            list.add(ChessMove(from, to, PieceType.QUEEN))
            list.add(ChessMove(from, to, PieceType.ROOK))
            list.add(ChessMove(from, to, PieceType.BISHOP))
            list.add(ChessMove(from, to, PieceType.KNIGHT))
        } else {
            list.add(ChessMove(from, to))
        }
    }

    private fun addSliding(
        list: MutableList<ChessMove>,
        from: Int,
        f: Int,
        r: Int,
        us: PieceColor,
        dirs: Array<Pair<Int, Int>>
    ) {
        for ((df, dr) in dirs) {
            var nf = f + df
            var nr = r + dr
            while (nf in 0..7 && nr in 0..7) {
                val to = makeSq(nf, nr)
                val target = squares[to]
                if (target == null) {
                    list.add(ChessMove(from, to))
                } else {
                    if (target.color != us) list.add(ChessMove(from, to))
                    break
                }
                nf += df
                nr += dr
            }
        }
    }

    companion object {
        const val START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

        private val KNIGHT_OFFSETS = arrayOf(
            -2 to -1, -2 to 1, -1 to -2, -1 to 2,
            1 to -2, 1 to 2, 2 to -1, 2 to 1
        )
        private val ORTHO_DIRS = arrayOf(-1 to 0, 1 to 0, 0 to -1, 0 to 1)
        private val DIAG_DIRS = arrayOf(-1 to -1, -1 to 1, 1 to -1, 1 to 1)

        private val CASTLING_MASK = IntArray(64) { 15 }.apply {
            this[0] = 15 and 2.inv()   // a1 rook -> clear WQ
            this[4] = 15 and 3.inv()   // e1 king -> clear WK, WQ
            this[7] = 15 and 1.inv()   // h1 rook -> clear WK
            this[56] = 15 and 8.inv()  // a8 rook -> clear BQ
            this[60] = 15 and 12.inv() // e8 king -> clear BK, BQ
            this[63] = 15 and 4.inv()  // h8 rook -> clear BK
        }
    }
}

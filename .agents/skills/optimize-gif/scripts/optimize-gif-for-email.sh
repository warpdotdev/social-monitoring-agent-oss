#!/usr/bin/env bash
#
# optimize-gif-for-email.sh — Convert video to email-optimized GIF
#
# Usage:
#   ./optimize-gif-for-email.sh [options] <input> [input2 ...]
#
# Options:
#   -w WIDTH     Target width in pixels (default: 600)
#   -f FPS       Frame rate (default: 25)
#   -c COLORS    Max colors for palette (default: 128)
#   -l LOSSY     Gifsicle lossy level 0-200 (default: 60)
#   -e ENCODER   "gifski" (quality) or "ffmpeg" (smaller) (default: gifski)
#   -o OUTDIR    Output directory (default: same as input, in "optimized/" subfolder)
#   -h           Show this help
#

set -o pipefail

# Defaults
WIDTH=600
FPS=25
COLORS=128
LOSSY=60
ENCODER="gifski"
OUTDIR=""

usage() {
    sed -n '3,15p' "$0" | sed 's/^# \?//'
    exit 0
}

while getopts "w:f:c:l:e:o:h" opt; do
    case $opt in
        w) WIDTH="$OPTARG" ;;
        f) FPS="$OPTARG" ;;
        c) COLORS="$OPTARG" ;;
        l) LOSSY="$OPTARG" ;;
        e) ENCODER="$OPTARG" ;;
        o) OUTDIR="$OPTARG" ;;
        h) usage ;;
        *) usage ;;
    esac
done
shift $((OPTIND - 1))

if [[ $# -eq 0 ]]; then
    echo "Error: No input files specified."
    usage
fi

# Verify dependencies
for cmd in ffmpeg ffprobe gifsicle; do
    if ! command -v "$cmd" &>/dev/null; then
        echo "Error: $cmd not found. Run: brew install $cmd"
        exit 1
    fi
done

if [[ "$ENCODER" == "gifski" ]] && ! command -v gifski &>/dev/null; then
    echo "Error: gifski not found. Run: brew install gifski"
    exit 1
fi

human_size() {
    local bytes=$1
    if (( bytes >= 1048576 )); then
        printf "%.1fMB" "$(echo "scale=1; $bytes / 1048576" | bc)"
    else
        printf "%.0fKB" "$(echo "scale=0; $bytes / 1024" | bc)"
    fi
}

process_file() {
    local input="$1"
    local basename="${input##*/}"
    local name="${basename%.*}"

    # Determine output directory
    local outdir="${OUTDIR:-$(dirname "$input")/optimized}"
    mkdir -p "$outdir"

    local output="$outdir/${name}.gif"
    local tmpgif
    tmpgif=$(mktemp /tmp/gifopt.XXXXXX.gif)

    # Probe input
    local probe
    probe=$(ffprobe -v quiet -select_streams v:0 \
        -show_entries stream=width,height,r_frame_rate,duration \
        -of csv=p=0 "$input" 2>/dev/null)

    local src_w src_h src_fps src_dur
    src_w=$(echo "$probe" | cut -d',' -f1)
    src_h=$(echo "$probe" | cut -d',' -f2)
    src_fps=$(echo "$probe" | cut -d',' -f3)
    src_dur=$(echo "$probe" | cut -d',' -f4)
    local src_size
    src_size=$(stat -f%z "$input" 2>/dev/null || stat -c%s "$input" 2>/dev/null)

    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "  $basename"
    echo "  Source: ${src_w}×${src_h} @ ${src_fps}fps, ${src_dur}s ($(human_size "$src_size"))"
    echo "  Target: ${WIDTH}px wide, ${FPS}fps, ${COLORS} colors, lossy=${LOSSY}"
    echo "  Encoder: ${ENCODER}"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

    local start_time
    start_time=$(date +%s)

    if [[ "$ENCODER" == "gifski" ]]; then
        # gifski: convert video directly to optimized GIF
        gifski --fps "$FPS" --width "$WIDTH" --quality 80 \
            -o "$tmpgif" "$input" 2>/dev/null

        if [[ $? -ne 0 ]]; then
            echo "  ✗ gifski failed"
            rm -f "$tmpgif"
            return 1
        fi
    elif [[ "$ENCODER" == "ffmpeg" ]]; then
        # ffmpeg two-pass palette method
        ffmpeg -y -v quiet -i "$input" \
            -vf "fps=${FPS},scale=${WIDTH}:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=${COLORS}:stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=3" \
            "$tmpgif"

        if [[ $? -ne 0 ]]; then
            echo "  ✗ ffmpeg failed"
            rm -f "$tmpgif"
            return 1
        fi
    else
        echo "  ✗ Unknown encoder: $ENCODER (use 'gifski' or 'ffmpeg')"
        rm -f "$tmpgif"
        return 1
    fi

    # Get intermediate size
    local mid_size
    mid_size=$(stat -f%z "$tmpgif" 2>/dev/null || stat -c%s "$tmpgif" 2>/dev/null)

    # Final optimization with gifsicle
    local gifsicle_out
    gifsicle_out=$(mktemp /tmp/gifopt-gs.XXXXXX.gif)
    gifsicle -O3 --lossy="$LOSSY" "$tmpgif" -o "$gifsicle_out" 2>/dev/null

    if [[ $? -ne 0 ]]; then
        echo "  ✗ gifsicle optimization failed, using encoder output directly"
        mv "$tmpgif" "$output"
        rm -f "$gifsicle_out"
    else
        # Only use gifsicle output if it's actually smaller
        local gs_size
        gs_size=$(stat -f%z "$gifsicle_out" 2>/dev/null || stat -c%s "$gifsicle_out" 2>/dev/null)
        if (( gs_size < mid_size )); then
            mv "$gifsicle_out" "$output"
        else
            mv "$tmpgif" "$output"
            rm -f "$gifsicle_out"
        fi
        rm -f "$tmpgif" 2>/dev/null
    fi

    local end_time
    end_time=$(date +%s)
    local elapsed=$(( end_time - start_time ))

    # Final stats
    local final_size
    final_size=$(stat -f%z "$output" 2>/dev/null || stat -c%s "$output" 2>/dev/null)
    local gif_info
    gif_info=$(gifsicle --info "$output" 2>/dev/null | head -5)
    local gif_frames
    gif_frames=$(echo "$gif_info" | grep -o '[0-9]* images' | grep -o '[0-9]*')

    local reduction=0
    if (( mid_size > 0 )); then
        reduction=$(echo "scale=2; 100 - ($final_size * 100 / $mid_size)" | bc | cut -d. -f1)
    fi

    echo ""
    echo "  Results:"
    echo "  ├─ After ${ENCODER}:  $(human_size "$mid_size")"
    echo "  ├─ After gifsicle:  $(human_size "$final_size") (${reduction}% further reduction)"
    echo "  ├─ Frames: ${gif_frames:-unknown}"
    echo "  ├─ Time: ${elapsed}s"

    # Warnings
    if (( final_size > 5242880 )); then
        echo "  └─ ⚠️  OVER 5MB — too large for email!"
    elif (( final_size > 1048576 )); then
        echo "  └─ ⚠️  Over 1MB ($(human_size "$final_size")) — consider reducing width or colors"
    else
        echo "  └─ ✓ $(human_size "$final_size") — good for email"
    fi
    echo ""
}

# Process all inputs
total_start=$(date +%s)
count=0
for input in "$@"; do
    if [[ ! -f "$input" ]]; then
        echo "Warning: $input not found, skipping"
        continue
    fi
    process_file "$input"
    count=$((count + 1))
done
total_end=$(date +%s)
total_elapsed=$(( total_end - total_start ))

if (( count > 1 )); then
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "  Processed $count files in ${total_elapsed}s"

    # Summary of output sizes
    local_outdir="${OUTDIR:-$(dirname "$1")/optimized}"
    if [[ -d "$local_outdir" ]]; then
        echo ""
        echo "  Output sizes:"
        total_bytes=0
        for gif in "$local_outdir"/*.gif; do
            sz=$(stat -f%z "$gif" 2>/dev/null || stat -c%s "$gif" 2>/dev/null)
            flag=""
            if (( sz > 5242880 )); then flag=" ⚠️  TOO LARGE"
            elif (( sz > 1048576 )); then flag=" ⚠️  >1MB"
            fi
            printf "  ├─ %-40s %s%s\n" "$(basename "$gif")" "$(human_size "$sz")" "$flag"
            total_bytes=$((total_bytes + sz))
        done
        echo "  └─ Total: $(human_size "$total_bytes")"
    fi
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
fi

#!/bin/sh

youpi_supported_os() {
    case "$1" in
        bookworm|trixie) return 0 ;;
        *) return 1 ;;
    esac
}

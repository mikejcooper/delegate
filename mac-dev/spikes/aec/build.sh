#!/bin/sh
# Builds the echo-cancellation spike's tools into build/ (the Info.plist is embedded for the permissions).
set -e
cd "$(dirname "$0")"
mkdir -p build
cat > build/Info.plist <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.local.aecspike</string>
  <key>NSMicrophoneUsageDescription</key><string>Echo cancellation test.</string>
  <key>NSAudioCaptureUsageDescription</key><string>Echo cancellation test.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>Echo cancellation test.</string>
</dict></plist>
P
E="-Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker build/Info.plist"
swiftc -O $E -o build/vpmic vpmic.swift
swiftc -O -parse-as-library $E -o build/transcribe transcribe_main.swift ../../../plugin/mac/macos/Transcriber.swift
swiftc -O $E -o build/callrec ../audio/callrec.swift
swiftc -O $E -o build/fakecall ../audio/fakecall.swift
echo built

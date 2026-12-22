#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Attribute outstanding heaptrack 1.5 allocations to WebKit call sites.

Usage: attribute.py DEBUG_FILE SMALL.zst SMALL.maps BIG.zst BIG.maps
Heaptrack's interpreted v3 stream has allocation definitions (a: bytes, trace),
stack nodes (t: IP, parent), instruction pointers (i), and allocation/free
records (+/-: allocation definition index). Values are hexadecimal. Summing
live bytes before heaptrack leak suppressions gives exact allocation sizes.
"""
import collections
import pathlib
import subprocess
import sys


def webkit_mapping(maps):
    ranges = []
    for line in pathlib.Path(maps).read_text().splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) == 6 and '/libwebkit2gtk-4.1.so.' in fields[5]:
            start, end = (int(value, 16) for value in fields[0].split('-'))
            offset = int(fields[2], 16)
            ranges.append((start, end, offset))
    base = next(start for start, _, offset in ranges if offset == 0)
    return base, ranges


def read_profile(profile):
    allocations = []  # Allocation definitions are zero-indexed.
    traces = [None]    # Heaptrack uses 0 for the end of a stack.
    ips = [None]
    live = collections.Counter()
    with subprocess.Popen(['zstdcat', profile], stdout=subprocess.PIPE, text=True) as stream:
        for line in stream.stdout:
            fields = line.split()
            if not fields:
                continue
            kind = fields[0]
            if kind == 'v' and fields[1:] != ['10500', '3']:
                raise ValueError(f'Unexpected heaptrack format: {line}')
            if kind == 'a':
                allocations.append(tuple(int(field, 16) for field in fields[1:3]))
            elif kind == 't':
                traces.append(tuple(int(field, 16) for field in fields[1:3]))
            elif kind == 'i':
                ips.append(int(fields[1], 16))
            elif kind == '+':
                live[int(fields[1], 16)] += 1
            elif kind == '-':
                live[int(fields[1], 16)] -= 1
        if stream.wait():
            raise RuntimeError(f'Could not decompress {profile}')
    if any(count < 0 for count in live.values()):
        raise ValueError('Unmatched free in heaptrack data')
    return allocations, traces, ips, live


def symbolize(debug, offsets):
    result = subprocess.run(['addr2line', '-a', '-f', '-C', '-i', '-e', debug],
                            input=''.join(f'{offset:#x}\n' for offset in sorted(offsets)),
                            text=True, capture_output=True, check=True)
    symbols = {}
    for line in result.stdout.splitlines():
        if line.startswith('0x'):
            current = int(line, 16)
            symbols[current] = []
        else:
            symbols[current].append(line)
    return symbols


def attribute(profile, maps, debug):
    base, ranges = webkit_mapping(maps)
    allocations, traces, ips, live = read_profile(profile)
    stacks = collections.Counter()
    counts = collections.Counter()
    for index, count in live.items():
        if not count:
            continue
        size, trace = allocations[index]
        offsets = []
        while trace:
            ip, trace = traces[trace]
            address = ips[ip] if ip else 0
            if any(start <= address < end for start, end, _ in ranges):
                offsets.append(address - base)
        stack = tuple(offsets)
        stacks[stack] += size * count
        counts[stack] += count
    symbols = symbolize(debug, {offset for stack in stacks for offset in stack})
    groups = collections.Counter()
    blocks = collections.Counter()
    for stack, size in stacks.items():
        names = [name for offset in stack for name in symbols[offset][::2]]
        if any('KeyBindingTranslator::KeyBindingTranslator' in name for name in names):
            group = 'KeyBindingTranslator constructor'
        elif any('PageClientImpl::accentColor' in name for name in names):
            group = 'PageClientImpl::accentColor'
        elif any('GLDisplay::create' in name for name in names):
            group = 'GLDisplay::create'
        elif names:
            group = 'Other WebKit: ' + names[0]
        else:
            group = 'No WebKit frame'
        groups[group] += size
        blocks[group] += counts[stack]
    print(f'{profile}: WebKit base {base:#x}, {sum(stacks.values())} live bytes', file=sys.stderr)
    return groups, blocks


def main():
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    debug, small, small_maps, big, big_maps = sys.argv[1:]
    small_bytes, small_counts = attribute(small, small_maps, debug)
    big_bytes, big_counts = attribute(big, big_maps, debug)
    delta = {group: big_bytes[group] - small_bytes[group] for group in small_bytes.keys() | big_bytes.keys()}
    print('small_bytes\tbig_bytes\tdelta_bytes\tdelta_blocks\tallocation_site')
    for group in sorted(delta, key=lambda group: (-delta[group], group)):
        print(f'{small_bytes[group]}\t{big_bytes[group]}\t{delta[group]}\t'
              f'{big_counts[group] - small_counts[group]}\t{group}')
    print(f'{sum(small_bytes.values())}\t{sum(big_bytes.values())}\t{sum(delta.values())}\t'
          f'{sum(big_counts.values()) - sum(small_counts.values())}\tTOTAL')


if __name__ == '__main__':
    main()

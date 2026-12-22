# Before stage 1 compiles, after distcc.pre.sh: compile with the native toolchain that
# build.d/native.sh mounted, once it is shown to be the same compiler as the emulated one
# (same predefined macros for C and C++, same machine code, links and runs). Then every
# compiler and binutils call goes to it, through the folder Portage puts first on PATH,
# with make and the shell and text tools that are the build root's very versions.
# docs/MODULES.md
if [ -n "${ODE_NATIVE:-}" ] && [ -x "$ODE_NATIVE/bin/gcc" ]; then
	nb=$ODE_NATIVE/bin F="-O2 -pipe -mcpu=$MCPU" ok=1 why=
	cmp -s <(/usr/bin/gcc $F -dM -E -x c /dev/null | sort) <("$nb/gcc" $F -dM -E -x c /dev/null | sort) || { ok=; why="C macros differ"; }
	[ -z "$ok" ] || cmp -s <(/usr/bin/g++ $F -dM -E -x c++ /dev/null | sort) <("$nb/g++" $F -dM -E -x c++ /dev/null | sort) || { ok=; why="C++ macros differ"; }
	if [ -n "$ok" ]; then
		d=$(mktemp -d)
		# a fortified copy, and a function with a big stack frame (stack-clash probes, if the
		# compiler adds them by default), compiled and linked by each: the same machine code,
		# and the same hardening flags on the program (BIND_NOW from -z now, PIE, RELRO)
		printf '#include <stdio.h>\n#include <string.h>\nint big(const char*s){char a[70000];memset(a,s[0],sizeof a);return a[s[0]%%7000];}\nint main(int c,char**v){char b[16];strcpy(b,c>1?v[1]:"ode");printf("%%s %%d\\n",b,big(b));return 0;}\n' > "$d/t.c"
		/usr/bin/gcc $F -D_FORTIFY_SOURCE=2 -c "$d/t.c" -o "$d/e.o" && "$nb/gcc" $F -D_FORTIFY_SOURCE=2 -c "$d/t.c" -o "$d/n.o" &&
			cmp -s <(objdump -d "$d/e.o" | tail -n +4) <(objdump -d "$d/n.o" | tail -n +4) || { ok=; why="machine code differs"; }
		[ -z "$ok" ] || { /usr/bin/gcc $F -D_FORTIFY_SOURCE=2 "$d/t.c" -o "$d/e" && "$nb/gcc" $F -D_FORTIFY_SOURCE=2 "$d/t.c" -o "$d/t" &&
			[ "$("$d/t" x)" = "$("$d/e" x)" ]; } || { ok=; why="a native-linked program didn't run"; }
		[ -z "$ok" ] || cmp -s <(objdump -d "$d/e" | tail -n +4) <(objdump -d "$d/t" | tail -n +4) || { ok=; why="linked machine code differs"; }
		[ -z "$ok" ] || cmp -s <(readelf -dW "$d/e" | grep -E "FLAGS|BIND_NOW|RELR"; readelf -lW "$d/e" | grep -E "GNU_RELRO|DYN") \
			<(readelf -dW "$d/t" | grep -E "FLAGS|BIND_NOW|RELR"; readelf -lW "$d/t" | grep -E "GNU_RELRO|DYN") || { ok=; why="hardening flags differ (-z now, PIE, RELRO)"; }
		rm -rf "$d"
	fi
	if [ -n "$ok" ]; then
		# Portage takes PATH from env.d and ignores ours, but puts FEATURES=distcc's
		# masquerade folder first for every package: its links now lead to the native
		# toolchain instead of distcc (build-kernel.sh has it first on PATH too).
		mkdir -p /usr/lib/distcc; [ -e /usr/lib/distcc/bin ] || ln -s . /usr/lib/distcc/bin
		find /usr/lib/distcc -type l -lname "$ODE_NATIVE/*" -delete   # an earlier run's
		for n in "$nb"/*; do ln -sfn "$n" "/usr/lib/distcc/${n##*/}"; done
		# make, only while it is the very same version as the build root's
		if [ "$("$nb/make" --version 2>/dev/null | head -1)" != "$(/usr/bin/make --version | head -1)" ]; then
			rm -f /usr/lib/distcc/make /usr/lib/distcc/gmake
			log "  (make stays emulated: not the same version)"
		fi
		# the shell and text tools: each only while it is the very package version, with the
		# same USE flags, installed in the build root (tools.list, from native-host.sh)
		if [ "${ODE_NATIVE_TOOLS:-0}" = 0 ] && [ -f "$ODE_NATIVE/tools.list" ]; then
			for l in /usr/lib/distcc/*; do case $(readlink -f "$l") in "$ODE_NATIVE"/tools/*) [ "${l##*/}" = make ] || [ "${l##*/}" = gmake ] || rm -f "$l" ;; esac; done
			log "  shell and text tools stay emulated (NATIVE_TOOLS=0)"
		elif [ -f "$ODE_NATIVE/tools.list" ]; then
			nt=0 off=
			while read -r t verdict; do
				if [ "$verdict" = ok ]; then nt=$((nt + 1)); else rm -f "/usr/lib/distcc/$t"; off="$off $t"; fi
			done < <(python3 - "$ODE_NATIVE/tools.list" <<'PYEOF'
import re, sys, portage
vdb = portage.db[portage.root]["vartree"].dbapi
arch = re.compile(r"^(abi_|amd64$|arm64$|elibc_|kernel_|userland_)")
seen = {}
for line in open(sys.argv[1]):
    t, pkg, cpv, *use = line.split()
    if pkg not in seen:
        inst = vdb.match(pkg)
        iuse = sorted(u for u in vdb.aux_get(inst[-1], ["USE"])[0].split() if not arch.match(u)) if inst else None
        seen[pkg] = bool(inst) and inst[-1] == cpv and iuse == sorted(use)
    print(t, "ok" if seen[pkg] else "differs")
PYEOF
)
			# and the other names of the ones left out (sed for gsed, awk for gawk, ...)
			for l in /usr/lib/distcc/*; do
				case " $off " in *" $(basename "$(readlink -f "$l")") "*) rm -f "$l" ;; esac
			done
			# configure scripts re-run themselves with CONFIG_SHELL, and write it into the
			# Makefiles as SHELL: their recipes and libtool run native too
			[ -e /usr/lib/distcc/bash ] && export CONFIG_SHELL=$ODE_NATIVE/tools/bash
			log "  native shell and text tools: $nt${off:+ (emulated, not the same:$off)}"
			unset nt off t verdict
		fi
		case " ${FEATURES:-} " in *" distcc "*) ;; *) export FEATURES="${FEATURES:-} distcc" ;; esac
		case ":$PATH:" in *:/usr/lib/distcc/bin:*) ;; *) export PATH=/usr/lib/distcc/bin:$PATH ;; esac
		# whatever asks which machine this is must hear the Pi's, not the PC's
		if [ "$(uname -m)" != "$(/bin/uname -m)" ]; then
			echo "native tools: uname says $(uname -m), the build root is $(/bin/uname -m)" >&2; exit 1
		fi
		# (bash's own HOSTTYPE and MACHTYPE too: a native bash takes them from the environment)
		# The pkg_* phases run against the installed system, not the build: there the build
		# root's own programs answer, never the PC's (glibc's preinst starts date, ls... with
		# its new loader, which can't run an x86 program). kernel.d/zz-distcc.sh removes this.
		sed -i '/^# ode-native begin/,/^# ode-native end/d' /etc/portage/bashrc 2>/dev/null || true
		cat >> /etc/portage/bashrc <<'BASHRC'
# ode-native begin (scripts/packages.d/native.pre.sh)
export HOSTTYPE MACHTYPE
case ${EBUILD_PHASE:-} in preinst|postinst|prerm|postrm|config)
	_p=":$PATH:"; _p=${_p//:\/usr\/lib\/distcc\/bin:/:}; _p=${_p//:\/usr\/lib\/distcc:/:}
	_p=${_p#:}; PATH=${_p%:}; unset _p CONFIG_SHELL ;;
esac
# ode-native end
BASHRC
		log "Compiling with the native toolchain in the build root ($("$nb/gcc" -dumpfullversion), $ODE_NATIVE)"
	else
		log "WARNING: native toolchain not used ($why): distcc or emulation"
	fi
	unset nb F ok why d
fi

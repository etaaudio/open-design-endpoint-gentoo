# Before stage 1 compiles, after distcc.pre.sh: compile with the native toolchain that
# build.d/native.sh mounted, once it is shown to be the same compiler as the emulated one
# (same predefined macros for C and C++, same machine code, links and runs). Then every
# compiler and binutils call goes to it, through the folder Portage puts first on PATH.
# docs/MODULES.md
if [ -n "${ODE_NATIVE:-}" ] && [ -x "$ODE_NATIVE/bin/gcc" ]; then
	nb=$ODE_NATIVE/bin F="-O2 -pipe -mcpu=$MCPU" ok=1 why=
	cmp -s <(/usr/bin/gcc $F -dM -E -x c /dev/null | sort) <("$nb/gcc" $F -dM -E -x c /dev/null | sort) || { ok=; why="C macros differ"; }
	[ -z "$ok" ] || cmp -s <(/usr/bin/g++ $F -dM -E -x c++ /dev/null | sort) <("$nb/g++" $F -dM -E -x c++ /dev/null | sort) || { ok=; why="C++ macros differ"; }
	if [ -n "$ok" ]; then
		d=$(mktemp -d)
		printf '#include <stdio.h>\n#include <string.h>\nint main(int c,char**v){char b[16];strcpy(b,c>1?v[1]:"ode");printf("%%s\\n",b);return 0;}\n' > "$d/t.c"
		/usr/bin/gcc $F -D_FORTIFY_SOURCE=2 -c "$d/t.c" -o "$d/e.o" && "$nb/gcc" $F -D_FORTIFY_SOURCE=2 -c "$d/t.c" -o "$d/n.o" &&
			cmp -s <(objdump -d "$d/e.o" | tail -n +4) <(objdump -d "$d/n.o" | tail -n +4) || { ok=; why="machine code differs"; }
		[ -z "$ok" ] || { "$nb/gcc" $F "$d/t.c" -o "$d/t" && [ "$("$d/t" x)" = x ]; } || { ok=; why="a native-linked program didn't run"; }
		rm -rf "$d"
	fi
	if [ -n "$ok" ]; then
		# Portage takes PATH from env.d and ignores ours, but puts FEATURES=distcc's
		# masquerade folder first for every package: its links now lead to the native
		# toolchain instead of distcc (build-kernel.sh has it first on PATH too).
		mkdir -p /usr/lib/distcc; [ -e /usr/lib/distcc/bin ] || ln -s . /usr/lib/distcc/bin
		for n in "$nb"/*; do ln -sfn "$n" "/usr/lib/distcc/${n##*/}"; done
		# make, only while it is the very same version as the build root's
		if [ "$("$nb/make" --version 2>/dev/null | head -1)" != "$(/usr/bin/make --version | head -1)" ]; then
			rm -f /usr/lib/distcc/make /usr/lib/distcc/gmake
			log "  (make stays emulated: not the same version)"
		fi
		case " ${FEATURES:-} " in *" distcc "*) ;; *) export FEATURES="${FEATURES:-} distcc" ;; esac
		case ":$PATH:" in *:/usr/lib/distcc/bin:*) ;; *) export PATH=/usr/lib/distcc/bin:$PATH ;; esac
		log "Compiling with the native toolchain in the build root ($("$nb/gcc" -dumpfullversion), $ODE_NATIVE)"
	else
		log "WARNING: native toolchain not used ($why): distcc or emulation"
	fi
	unset nb F ok why d
fi

# Before stage 1 compiles (build-packages.sh sources *.pre.sh first): send compile jobs to
# the host's native cross-compiler when build.d/distcc.sh set one up. distcc itself is
# emerged --oneshot (not in @world), so the lean root leaves it out of the image.
# docs/MODULES.md
if [ -n "${ODE_DISTCC:-}" ]; then
	gcc_next=$(portageq best_visible / sys-devel/gcc | sed 's|^sys-devel/gcc-||')
	if [ "$gcc_next" != "$ODE_DISTCC_GCC" ]; then
		log "WARNING: the native compiler is gcc $ODE_DISTCC_GCC, this build uses $gcc_next: no distcc"
	else
		log "Compiling with the host's native gcc $ODE_DISTCC_GCC (distcc, $ODE_DISTCC)"
		# Just the client. Its ebuild would pull ~20 more packages (desktop and Python build
		# tools, all compiled under emulation) for parts we don't use: install what it needs
		# to build and run, popt, libiberty (binutils-libs) and its account, then distcc itself without the rest.
		emerge --oneshot --noreplace --quiet-build dev-libs/popt sys-libs/binutils-libs acct-user/distcc
		USE="-zeroconf -gtk -gssapi -xinetd" emerge --oneshot --noreplace --nodeps --quiet-build sys-devel/distcc
		# the masquerade links that send "gcc" through distcc (Portage puts /usr/lib/distcc/bin
		# first on PATH). distcc's own install left them out here, so they're made directly.
		for c in gcc g++ cc c++ gcc-16 g++-16 c++-16; do
			for p in "" aarch64-unknown-linux-gnu-; do
				[ -e "/usr/bin/$p$c" ] && ln -sfn /usr/bin/distcc "/usr/lib/distcc/$p$c"
			done
		done
		export DISTCC_HOSTS=$ODE_DISTCC DISTCC_DIR=/var/tmp/.distcc
		mkdir -p "$DISTCC_DIR"
		printf 'int ode(int a){return a*3;}\n' > /tmp/ode-distcc.c
		# the way a build calls it: plain compiler name, distcc found first on PATH
		cc_is=$(PATH=/usr/lib/distcc/bin:$PATH; readlink -f "$(command -v aarch64-unknown-linux-gnu-gcc)")
		if [ "$cc_is" = /usr/bin/distcc ] &&
			PATH=/usr/lib/distcc/bin:$PATH DISTCC_FALLBACK=0 \
				aarch64-unknown-linux-gnu-gcc -O2 -c /tmp/ode-distcc.c -o /tmp/ode-distcc.o; then
			export FEATURES="${FEATURES:-} distcc"
			export PATH=/usr/lib/distcc/bin:$PATH   # build-kernel.sh's make too
			log "  distcc works: emerge and the kernel compile natively"
		else
			log "WARNING: distcc failed a test compile (the compiler is $cc_is): compiling under emulation"
			unset DISTCC_HOSTS
		fi
		rm -f /tmp/ode-distcc.c /tmp/ode-distcc.o
	fi
fi

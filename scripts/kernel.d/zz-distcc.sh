# After the kernel (and any kernel choices) are built, last of kernel.d: take distcc back
# out of the build root (packages.d/distcc.pre.sh put it in), with the account it added.
# docs/MODULES.md
if [ -n "${ODE_DISTCC:-}" ] && [ -x /usr/bin/distcc ]; then
	PATH=${PATH#/usr/lib/distcc/bin:}
	emerge --unmerge --quiet sys-devel/distcc acct-user/distcc acct-group/distcc >/dev/null 2>&1 || true
	sed -i '/^distcc:/d' /etc/passwd /etc/shadow /etc/group /etc/gshadow 2>/dev/null || true
	rm -rf /var/tmp/.distcc /usr/lib/distcc   # with the links distcc.pre.sh made
fi
# the native toolchain (packages.d/native.pre.sh) is reached through /usr/lib/distcc as well;
# build.sh unmounts it
if [ -n "${ODE_NATIVE:-}" ]; then
	PATH=${PATH#/usr/lib/distcc/bin:}
	unset CONFIG_SHELL
	rm -rf /usr/lib/distcc
fi

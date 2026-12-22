# ODE's accounts get the same numbers in every image (rootfs/usr/share/rpi-audio/accounts).
# Packages and installers take whatever is free, which differs from build to build, and
# saved settings then belong to the wrong account after an update. docs/MODULES.md
while read -r name id _; do
	case $name in ''|\#*) continue ;; esac
	old=$(getent group "$name" | cut -d: -f3) || true   # not in this image
	if [ -n "$old" ] && [ "$old" != "$id" ]; then
		groupmod -g "$id" "$name"      # stops the build if the number is taken
		find / -xdev -gid "$old" -exec chgrp -h "$name" {} +
	fi
	old=$(id -u "$name" 2>/dev/null || true)
	if [ -n "$old" ] && [ "$old" != "$id" ]; then
		usermod -u "$id" "$name"
		find / -xdev -uid "$old" -exec chown -h "$name" {} +
	fi
done < /usr/share/rpi-audio/accounts

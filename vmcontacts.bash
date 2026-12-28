# bash completion for vmcontacts

_vmcontacts()
{
	local cur prev words cword
	_init_completion || return

	case $prev in
	import)
		COMPREPLY=($(compgen -W 'aws aliyun gcp docker proxmox openstack wireguard ssh-config remmina json' -- "$cur"))
		return ;;
	--address)
		COMPREPLY=($(compgen -W 'auto public private' -- "$cur"))
		return ;;
	--home)
		_filedir -d
		return ;;
	esac

	if [[ $cur == -* ]]; then
		COMPREPLY=($(compgen -W '--verbose --quiet --help --version --home --json --endpoint --window --account --group --option --address --secret-env' -- "$cur"))
		return
	fi

	if [[ $cword -eq 1 ]]; then
		COMPREPLY=($(compgen -W 'list connect status import export power password' -- "$cur"))
		return
	fi

	case ${words[1]} in
	connect|power|password)
		if [[ $cword -eq 2 ]]; then
			COMPREPLY=($(compgen -W "$(vmcontacts list --json 2>/dev/null | sed -n 's/^ *"name": "\([^"]*\)",$/\1/p')" -- "$cur"))
		elif [[ ${words[1]} == power ]]; then
			COMPREPLY=($(compgen -W 'start stop reboot' -- "$cur"))
		fi
		return ;;
	esac

	_filedir
}

complete -F _vmcontacts vmcontacts

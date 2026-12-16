snap () {
	D=$S/snap/$1 
	rm -rf $D
	mkdir -p $D
	cd ~/projects/transposer
	rsync -a --exclude vendor --exclude .git --exclude .venv --exclude __pycache__ --exclude dev/detector/pod ./ $D/ && ln -s ~/projects/transposer/vendor $D/vendor
}

# Push Cherry Server Panel to GitHub

Repo: https://github.com/hate-u2/Cherry-Server-Panel

Run these in the VS Code terminal, inside your project folder.

## Every time you push

Change the message in quotes first.

```bash
git pull
git add .
git commit -m "Updates to Cherry Server Panel vx.x.x"
git push
```

If `git pull` stops with an error, fix that before running the rest.

## Check what changed

```bash
git status
```

## First-time setup (only once)

Skip this if the folder is already linked (`git remote -v` shows the repo).

```bash
git init -b main
git remote add origin https://github.com/hate-u2/Cherry-Server-Panel
git fetch
git reset origin/main
git branch -u origin/main
```

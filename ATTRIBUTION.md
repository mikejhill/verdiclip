# Attribution

VerdiClip's feature set was inspired by [Greenshot](https://getgreenshot.org/),
a free and open-source screenshot tool. VerdiClip is a separate project and is
not affiliated with the Greenshot project.

Thanks to the Greenshot team for the tool that inspired this one.

## Video files

Screen recordings are written by [FFmpeg](https://ffmpeg.org/), with the x264
and libvpx encoders, through [PyAV](https://github.com/PyAV-Org/PyAV).
VerdiClip doesn't include them: installing it also installs PyAV from PyPI,
whose package holds these libraries under their own licenses (LGPL, GPL and
BSD).

## Emoji catalog

The emoji picker's names, keywords, and groups
(`src/verdiclip/assets/emoji/emoji.tsv`) come from
[emojibase-data](https://github.com/milesj/emojibase), which is used under the
MIT License:

> MIT License
>
> Copyright (c) 2017-2019 Miles Johnson
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.

The emojis themselves are drawn with the color emoji font installed on the
computer; none are included.

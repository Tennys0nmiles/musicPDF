"""The detector: a small fully convolutional network (an encoder down to 1/32 and a
feature-pyramid decoder back to 1/2), which outputs, at half the input's resolution:

- a heatmap per symbol class (classes.SYMBOLS): a peak at each symbol's center;
- 4 numbers per cell: the center's offset within the cell (x, y), and the symbol's width
  and height as log(size / staff space);
- a mask per line-like mark (classes.MASKS).

The input is one gray channel, ink = 1, paper = 0, at classes.SP pixels per staff space."""
import torch
import torch.nn as nn
import torch.nn.functional as F

ENC = (24, 48, 96, 144, 192)   # channels at 1/2, 1/4, 1/8, 1/16, 1/32
BLOCKS = (0, 1, 2, 3, 2)       # residual blocks after each step down
DEC = (32, 48, 64, 96, 128)    # decoder channels at the same scales


class ConvBN(nn.Sequential):
    def __init__(self, cin: int, cout: int, k: int = 3, stride: int = 1, dilation: int = 1):
        super().__init__(nn.Conv2d(cin, cout, k, stride, dilation * (k // 2), dilation=dilation, bias=False),
                         nn.BatchNorm2d(cout), nn.ReLU(inplace=True))


class Res(nn.Module):
    def __init__(self, c: int, dilation: int = 1):
        super().__init__()
        self.a = ConvBN(c, c, dilation=dilation)
        self.b = nn.Sequential(nn.Conv2d(c, c, 3, 1, dilation, dilation=dilation, bias=False), nn.BatchNorm2d(c))

    def forward(self, x):
        return F.relu(x + self.b(self.a(x)))


class Detector(nn.Module):
    def __init__(self, n_symbols: int, n_masks: int):
        super().__init__()
        self.stem = nn.Sequential(ConvBN(1, ENC[0], stride=2), ConvBN(ENC[0], ENC[0]))
        self.down = nn.ModuleList()
        for i in range(1, len(ENC)):
            # the coarsest blocks look wider (dilated): context to tell a dot from a staccato
            self.down.append(nn.Sequential(ConvBN(ENC[i - 1], ENC[i], stride=2),
                                           *[Res(ENC[i], dilation=2 if i == len(ENC) - 1 and j else 1)
                                             for j in range(BLOCKS[i])]))
        self.lat = nn.ModuleList([nn.Conv2d(e, d, 1) for e, d in zip(ENC, DEC)])
        self.up = nn.ModuleList([nn.Conv2d(DEC[i + 1], DEC[i], 1) for i in range(len(DEC) - 1)])
        self.smooth = nn.ModuleList([ConvBN(d, d) for d in DEC[:-1]])
        d = DEC[0]
        self.trunk = ConvBN(d, d)
        self.hm = nn.Conv2d(d, n_symbols, 1)
        self.reg = nn.Conv2d(d, 4, 1)
        self.mask = nn.Conv2d(d, n_masks, 1)
        nn.init.constant_(self.hm.bias, -4.0)    # few cells hold a symbol
        nn.init.constant_(self.mask.bias, -3.0)

    def forward(self, x):
        feats = [self.stem(x)]
        for d in self.down:
            feats.append(d(feats[-1]))
        y = self.lat[-1](feats[-1])
        for i in range(len(feats) - 2, -1, -1):
            y = F.interpolate(self.up[i](y), size=feats[i].shape[-2:], mode="nearest") + self.lat[i](feats[i])
            y = self.smooth[i](y)
        y = self.trunk(y)
        return self.hm(y), self.reg(y), self.mask(y)


def count(model: nn.Module) -> int:
    return sum(p.numel() for p in model.parameters())

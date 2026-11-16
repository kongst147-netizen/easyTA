# -*- coding: utf-8 -*-
"""冻结的 colormap LUT（v3.2.4 启动优化；自动生成，勿手改）。

生成：python v2/tools/freeze_colormaps.py --write
校验：python v2/tools/freeze_colormaps.py --check
公式与 ui_qt.plotting.make_lut() 完全一致（matplotlib 3.9.4）：
  cmap(linspace(0,1,256)) * 255 -> rint/clip -> uint8，alpha=255。
数据按 zlib+base64 存储；plotting.make_lut() 命中时不再 import matplotlib。
"""
import base64
import zlib

import numpy as np

GENERATED_WITH = "matplotlib 3.9.4"
LUT_SIZE = 256
ORDER = ['RdBu_r', 'seismic', 'coolwarm', 'bwr', 'Spectral', 'viridis', 'plasma', 'inferno', 'magma', 'turbo', 'cividis', 'jet', 'twilight', 'RdYlBu', 'rainbow']

_DATA = {
    "RdBu_r": (
        "eNoNwwdQFQQAgOGWM/dILQtEljgiJCJx4YyOoihNPcpJECqHkShhKAdJYhAcRXGiBElAEIjs"
        "jcTeG2RveKw3eJP3uL/33X0LTM+z0OwSi8ydWGzhwhLLqyy1cmPZPneWH/BghbUnKw97seqo"
        "N6uP+7DGxo+1tv6s+ziA9Z8EssE+mI2fh7LpZBivnwrnjTMRbHaI5M2z0bx1Pgadi3HoOiag"
        "55TI1m/+Rd8lCcMryRi5PsHYLQWTa0/Z7p7Kjutp7LqRztue6Zh+n4HZrUx2e2dhficbC58c"
        "3vPNxfLHPPb452P1UwF7AwrY/3MhB4KKOPjLMw6FFHM49D+O/VaCze+l2IaXYfegHPuHFZyM"
        "rOR0VBUOf1VzNqaWC7F1OMbX45zQwOXERlyTmrj2pJnrT1u4mdaKV0Yb3lnt+OR04Jf3HP+C"
        "TgKKuggs7ia4pIfQsl7Cyvv4o6KfB5X9PKwe4M+aQaJrh4ipGyK2YZj4xhESm0ZIah4lpXWM"
        "1LZxMtrHyeoQkNs5QX7XBEXdkxT3TFHaN0V5/zRVAzPUDAqpHxbSOCKiaVREy6iY1jEx7eNi"
        "OgRiOgUSuiYk9ExK6NXun5plYHqWIe3hGSmjQiljIikC7QmxjCmJjGlt4awMkVSORCZnVlsm"
        "VyBXKFDI5ShkUpRSCcpZEUqJEKV4GpVoEpVQgGpmDNX0CKrJIeYmBpgT9DE33svcWDfq0U7U"
        "Ix2oh9tQD7WgGWxC09+Apq8eTW8t8z3VzHdXMt9VzvzzEjTtxWhaC9E056FuyEZdl4m6Jo25"
        "qhTmKpJRlSWiKolHVRyLsvAxyvwolLmPUGRHoMgMR5Eehjz1V+QpIciTg5Al3kf2zz1kcXeR"
        "/u3L7GMfJFG3ET/6AVGEF8JwT2bCbjAV+h2TId8yEeSG4L4r4/euMHrXhRFfZ4bvfM2Q9yUG"
        "vS4wcPMcfR5f0evuQI/babpdv6Dr8gk6nT+jw/FT2i/a0XbuI1q/tKX5zIc0nbKh4cQH1Nsf"
        "o87uKDW2R6i2OUTlcWsqjhykzHo/pfv3UWK1l2LLPTyzeJ/C3ZYUmFqQv/Ndck3MyTE2I8vg"
        "HTL1TMnQ2UXa5p2kbtpBysbtJG0wIeE1E+LWbyNm3Tai1xoTucaYiNVGhK8yImylEaErDAle"
        "bkjgMgMCXjXAf6k+fkv08Vm8ldvatxbp4blQD48FW3B/ZQtuL+ty9SVdXF7UwekFHf4HrWfS"
        "Nw=="),
    "seismic": (
        "eNol0T9IlWEYhvHj0ODg0ODg4ODQ4NDg4NDQ4OAgJGEgVCAkYSRRIGQgFP1BKyVDDUMrwwol"
        "oyIrK0UrC6MioxJFKyUrJUMrQysju7oeGn4Hzjnf977Pc9+JxDoSifXaoEJt1GYVaYu2apu2"
        "a4d2qUy7tUcV2qv9OqRKHVGNalWnBjWqSad1Vq26oHZ16LKuqlM3dVs96tU9PdCAHuupBvVC"
        "QxrRqN5oQpP6qGnNaFZf9V0L+qnfWiYpCVasgORkSEmBlSshNRXS0iA9HTIyYNUqyMyE1ash"
        "Kwuys2HNGli7FnJyIDcX8vIgPx8KCqCwEDZtgqIiKC6GkhIoLYWdO6GsDMrLoaIC9u2Dgweh"
        "qgqqq6G2FurrobERmpuhpQXOnYO2NujogCtXoLMTurqguxv6+qC/HwYG4MkTGByEly9heBjG"
        "xmB8HCYnYWoKZmZgbg7m52FxEZaWYHmZ/x/xJX6MP+OheDheipfjkDgsDo3D45K4LC6Ny2OI"
        "GCaGiuFiyBg2ho7hY4lYJpaK5WLJWDaWjuUjhAgjQolwIqQIK0KL8CLECDNCjXAj5Ag7Qo/w"
        "o4QoI0qJcqKkKCtKi/KixCgzSo1yo+QoO0q3/L+JBH/0W7/0Qwv6rm/6oll91idN64Pe650m"
        "9FavNaoRDemVXui5numpHuuRHuqB7uuuetWjO7qlG7qua7qqy7qki2rXBZ1Xq87qjE6pSSd1"
        "Qg2q03EdU42O6rAqdUgH9A95YlZ/"),
    "coolwarm": (
        "eNoNw0lU1AUAwOFLlw5dOnTp0KVXviyzzXzhQiQaYggKhCgSoghBSChCEAoKhCJBgKCIIqAg"
        "CCEIsu/7MiwDM8zGvq/DrH+2mV99730WJxo5YNfMQfsWDjm0cfh0O5ZOnVj93MUPLj0cce3F"
        "+lwfR8/386P7IDYeYo57DmF7UcIJLyl23jJO+six91Xg8JuS0/6jOAaM4RQ4jvPVCVyCJjkT"
        "PI1ryAxnQ2dx+3OO8+HzuN9cwCNikQu3lvCMWuZi9Apef61yOXYN77tqfo1T4xu/jl+CBv9E"
        "LVeSdAQk6wi8r+dqqoGgNCPXHxoJThf4I2OD0McbhGVuEv50kxtZW0TkbBH5bJtbudtE5e0Q"
        "/WKHmPwdYl+auFNoIq7IxL1iM/GvzCSUmEksNZNUZia53EzKG0itgLRKeFAF6TXwqBYe18GT"
        "eshsgKxGyG6CnGYzz1vM5LaayWszk99uoqDDxMtOE0VdJv7t2qG4e4eSnh1Ke7d5LdqmXLTF"
        "m74tKvo3qRrYpHpgg5rBDWrFAvViIw1DRhqHDTQN62mR6GmV6GiTammXaugYWafr/90yNT2y"
        "NXrlq4jkK/QplulXLDGoWESsXGBIOc+wcg6JchapaoYR1TQy1RRy1SQK1QRK1Riq0VFGVSrG"
        "VErGlXImlDImFVKmFBKm5UPMyMXMygaZG+lnfqSPBWkvi5IeliRdLA13sjzUzspQG6viFlYH"
        "m1kbaETd34C6r451UQ0aUTWa3kq0PRVou8vRdpWh6yxF11GCvr0YfVsRhtZCDM0FGJryMTTm"
        "YWzIxVj/DGNdNkJtFkJ1JkLVE4TKDISKRwjlDxHK0hBepyKUpCC8SkYo/gehKBGh8G+EgnsI"
        "+XEIL+4g5MZifB6DMScaY/ZtDE8jMWRGYHh8A0NGOPr0MPQPQtGlhaC7H4wuJQht0jW0iYFo"
        "En5HE3+F9Th/1u/6oY71ZS3Gh7Uob1Zve7ESeYmVm54sh19gKewXFkPdWQxxY+H6OeavnWUu"
        "8AyzAS7M+Dsz7efEtK8jUz6nmLzswMSlk4x72jHm8ROj7rao3I6jcLVB7nIMmfNRRhytkZ46"
        "gsTeimG77xHbWjJoc5iBYwfptz6AyMqCXsvv6Dm0n26Lb+ncv4+Ofd/Q9tXXtO79kpY9X9C0"
        "ey+Nuz6n/sM91H3wGTXvf0r1e7upfPcTKt7ZRfnbH1P21kf8B6OtBzA="),
    "bwr": (
        "eNol03FklWEYhvFjZmZmZiYzmZnMJJOZZDLJJEkmSSaZTGYmmWQmkyTJzCSTmUmSJEmSSZKZ"
        "mcxMZiZJkszMJJmZ9Mutfw7nnO973+e57+sqFCgqoriYkhJKSykro7ycigoqK6mqorqaXbuo"
        "qaG2lt27qaujvp6GBvbsobGRpib27mXfPpqb2b+flhZaWzlwgIMHaWvj0CHa2zl8mCNH6Ojg"
        "6FGOHeP4cU6c4ORJOjs5dYrTpzlzhrNn6eri3DnOn6e7mwsX6Onh4kV6e+nro7+fS5e4fJmB"
        "Aa5c4epVBgcZGuLaNYaHuX6dGze4eZNbt7h9mzt3GBlhdJSxMe7e5d49xse5f5+JCSYnmZri"
        "wQMePuTRIx4/5skTnj7l2TOeP+fFC16+5NUrXr9mepo3b3j7lnfveP+emRlmZ5mbY36eDx9Y"
        "WGBxkaUlPn5keZmVFVZX+fSJz5/58oWvX/n2je/f+fGDtTXW19nYYHOTnz/59Yvfv9naYnub"
        "nR3+/OHvX/8/8iU/5s88lIfzUl7OITksh+bwXJLLcmkuzxAZJkNluAyZYTN0hs8SWSZLZbks"
        "mWWzdJZPCAkjoSSchJSwElrCS4gJM6Em3IScsBN6wk8JKSOlpJyUlLJSWspLiSkzpabclJyy"
        "U3rKDwSBIVAEjkASWAJN4AlEgSlQBa5AFtgCXeALhIExUAbOQBpYA23gDcSBOVAH7kAe2AN9"
        "4I8EkSFSRI5IElkiTeSJRJEpUkWuSBbZIl3ki4SRMVJGzkgaWSNt5I3EkTlSR+5IHtkjfaHg"
        "H1uX/B8="),
    "Spectral": (
        "eNoNj3lM1XUAwNfaWltrba2ttbbW2lpba22NaWZzTnnAezx4XHIJIeJ9FqYyimEUUUzTyIxL"
        "4AG/H/fN4z6MCEESRSRE4hDkvq93v9/30/vj89/n88cn+4X96F90Je8lV6SXVRS+oqL4VTdK"
        "X3Oj/HV3Kt9wp/pNDwxveVD/tprGd9Q0v6uh9T0N7e970vGBJ50faun6SEv3x17c+8SLf1y8"
        "6dvpTf8uHQO7dQzu8WForw9P9ukYdtXxVOXNiLs3o2ovxjy9GPfSMqHTMumrZcrPk+cBnkwH"
        "apgJ1jAXqmY+TM1CuAeLER4sRbqzEuXO6lE31o67sX5CxeYpFVtnXNk+5+QrFcYLbhgveWCM"
        "UWP6RoMpzhPTFS3mBC/MiTosST5Ykn2xXPPDet0fa0oA1puB2P4IwpYWjC0zBHtWKHZ9GPb8"
        "cBzyFziKInCUHEIpj0SpjEKpPoJSewyl7gRKw0mUptMoLWdR2s6h3PkSpSMapfMCStdFlO7L"
        "iJ4YRG8s4v63iAdxiP54xMAVxGACYugHxHAiYiQJMfozYjwZ8ewqYvIXxNQNxHQKYuYmYvYW"
        "Yi4VsZCOWMxELGUhlnMQK7mItXxYL4CNItgsga0yMFaAqQrMNWAxgK0e7I3gaAalFUQ70I4Q"
        "bSiiBYdoxq40YlMasDrqsDgMmB01mOxVGO2VbNvK2bKVsWkrYcNazLq1kDVrAasWiRVLPsvm"
        "XJbMehbN2SyYspg3ZTJnzGDWmMb0dhqTW+lMbKYztpHByHoGw2uZDK1m8njlNo+cPFzOos/5"
        "1LuYTc9CNnfnc+icy6FjVs+dGT2t03qan+fSOJVL3WQetc/yqJ7Ip2I8n7IxiZJRicL/JKQR"
        "ibynEjnDErefSKQPSaT+K/H7oETKY4kbAxLXHkkk90skPZRJfCCT0CcTf18mrlcm9p7M5R6Z"
        "i90y0XdlznfJnPlb5lSnzPG/ZI7+WUBUWyGRLUVENBUT3lDCQUMpITVlBFWVc6CiHP/SCnyL"
        "K9EVVqGVqtHk1eChr8Ut24BrZh370uvZm9rAnluNfP5bE5/92syn11vYcbUVl+Q2XH5qZceP"
        "Lez8vpld3zWxO97pxTn9WGcX4+wvGdj/dS2q6Brcz1ejPluF5nQl2pMVeB8rR3ekDN/DJfgf"
        "KuZAeBGBBwsJDikgNEgmLEAi3C+fCJ88/gcYSOnM"),
    "viridis": (
        "eNot0v1P1AUcwPHVarVarVYrnu/O4xCQJ0+QJ3n0Hr6aEiohIiIKxIOAIM/Pz3fccffNfCjL"
        "LLMssyyzNDMttSjSKNRQRAFBga21tbbW2lp793H1w+s/eJnuycB0bybm+9Zivn8dlgeysTyY"
        "g+WhDVgezsX6SB7WRzdhfSwf6+MFWJ8oRHmyCOWpYpSnS1A8SlG8ylC8y1F8KlB8t6JoKlG0"
        "VSi6ahR9DYp/LYqhDiWgHiWwASWoEWtwE9YQEdqMNawFa3grlog2LEaxqB1LZAfmqE7M0SKm"
        "C1NsN6Y4Ed/D0gSR2Etqkki2kZpiIyXVTorJTrK5j2RLH0lWoThIXCaWixVOElaKNCdLnhXp"
        "/cSvEqv7iVsjMlzEPicyXcRkiXUuorPFejeLc8QGN1G5YqObyDyxyc2izSLfjbFAxViosvB5"
        "USSKVSJKRKlK+BZRphJWLirEVpXQSlGlEnLXNlGtsqBG1KoE14l60aAS1CiaRLNKYItoVZnf"
        "JtpFh0pAp+j6j6Fb9IheFX+bsKvo+4RDON3M6xcu4XajU8ULYrt40YV2x/92utDsErv70bwk"
        "XhZ7xCtONK868dsrXnPgt8+B5nXxRh+a/eLNu+xoDtjRvmVD+7YN3cFedO/0Mu9dcagH/Xvd"
        "+B/uxvB+F4YPugg40sl8EfhhB0EftRN8tJ2Qj9sIPdZK2CcthH/awsLjzRhPNBF5opGozxqJ"
        "PtlAzOf1xJ2qI/6LWhJO15B0uprkM9tI/bIK01eVWM7Kv3MVLD9XzorzZaR9vYX0b0pZPVBC"
        "xkAxmd8WkfVdIdmDBeQM5pP7/WbyLuSRf3EjhRdzKfohh5Kh9ZQNZVPxYxaVP62lejiT2uEM"
        "6i+toenSKloup9N+JY3OKyvp+fkZbCPLcIwo9F+1oF41s/3aUnZeS2H3aDJ7RhPZe30J+67H"
        "s38slgNj0Ry8sZhDNyI5fNPIkZsRHB0P59h4KMcnFnByIohTE4GcmQzg7KSB85N6Bm7pGLyl"
        "5cKUhqEpX4anfLg87c3ItBej056M3fZk/LYHk2L6jgczdzyZE7/MePHrjDe/zfjw+4wvf8z6"
        "8eeslr9mdfw9p+efOQP/ArWgSYk="),
    "plasma": (
        "eNoNwwlcDXYAwHHVey87bPax2czHhvVeSStJK0mkREokHXSQEqWVmkSRUnTf992r3uttzMYY"
        "H8aMMXPNWGPmmOZqLat0916//b+fz3fc2HTGG2YwwTCTiYZZTJLlMFmWyxRZHlNl+UyXFWAk"
        "K0QhLcREWoSptBgzaQnm0lIspGVYSsuxEq0lFdhIKrGVVGEn2kuqcZDUsEB0lNTiZFCHs+hi"
        "UM9S0dWgATcDJe76Sjz0G1kpeuo34SV66zfjo9eMn7hGT4W/GKCnJkhcLwaPaSFEDBXDxE1j"
        "NISLEWKkGCVGizFirJ6GbWKcGC/uEBP0NSSKuw00JInJEg0pkhZSpS2kiftlatIN1WSMVZP1"
        "iorsV1XkvqYi7/Vm8sc1U/hGE0VvNlEyvpHSt5SUTVBS8XYDle/UUzWxnpp366h9r5a6SbU0"
        "vF+DcnI1jVOqaPqgCtWHlainVtAyrRzN9DK++KiUA0YlHFSU8KVxMYdMivh6RiGHTQs4MjOf"
        "b8zyOGqeyzGLHL6dlc1xyyxOzM7kpFUGp+Zk8J11Oqdt9nPGdh/fz03jrF0qP8zbyzn7FM7P"
        "T+ZHhz1cWJjERcfd/LRoF5ecEvnZOYHLixO44rKTq0t2cNU1nmvLtnPdLY5f3LdxY/ln/OoR"
        "y80VMdzyjOG3VVtp9YqmdXUUv3t/ym2fSO74buEPvwjurhX9w/kzYDP3AjdxPyiMB+s28iA4"
        "lIcbQvgrJIRHoRto2xhMW9h6/t68jsfhQTyJCOTJlkCeRgbwLMqfZ9Freb51De0xfrTH+vLP"
        "Nl864nzo2O7Nv/Gr6dzpRWfCKl4kevLfLjFpJV17VtCV7EF3ynK6U93pSXPj5T4xfRm9Ga70"
        "Zi6lL3sJfTku9Ocupj/fmYECsdCJgeJFDJY4Mli6kKHyBQxVODBU5cBw9XyGa+wZrpvHSL0d"
        "I8q5jDTaom0SVTZo1Z+g1Vij/XwOugNW6A6Kh2aj+8oS3eFZ6I5YoDsqHjNn9PjHjJ4wY/Sk"
        "eGomo6dNGT0jnp2B7px43gTdBWN0F8VL4mUFuisKtNfkaK+LN8SbckZuGTHSKt42YviOeNeI"
        "oXvifTmDD8VHcgbaxMdy+p8q6H+uoK9d7DCmt9OYly/ELmN6eozp7lXQ3Sena8CIrqFp/A8N"
        "NXd6"),
    "inferno": (
        "eNoNwwlQVHUAwGFArn37OOUUEBAkDjnlvuS+BBEQCOQ+BXafQ2lpRTmMZpmZQ6Wlw5iZjl2O"
        "lWPlWFk5WllZmWPmmJlp5hHtssAer/n1/2Y+OztH7O2csLd3Fl1xsJdwcJBFd+Y5eOI4z1v0"
        "wcnRH2fHQFycgnB1CkHjHIrksgitSySyaxRurjG4a+Lw1MTjJSXhLaXgo03FV5uBnzaLADmX"
        "QDmfILmQYLmYhXIpoXIF4XIVEXI1kXItUXId0doGYrSNxGmbide2kCitJllqI0XqIFXqJF3T"
        "TaamhyxNLzmaPvI0/eRrBiiQBimS1lAilkpDlGuHqRSr5BGqxRo3HbVinbuOenc9qzz0NIrN"
        "ngotYquXQpu3QrvYOV+hW+zxUejzVegXB/0UhsRhfwVdgIJeXBuoMCo+tEBhnbg+SOHRYD0b"
        "xMdC9Dwhji3U89RCHZtCdYyH6dgcNsKW8BG2is8sGmabuD1iiOfFFyKH2Ll4DRPii1GDvCzu"
        "fmCAV8Q90f3sjeljUtwX28tr4utxPRxY0s3BJV0ciu/icEInbyZ08HZiB+8mtXMkqY2jyat5"
        "L6WVD8RjS1s4nvogH6Y183FaEyfSGzmZsYpPMhv4LKueU9l1fJ69ki9zajmdu4IzeTWcza/m"
        "q2XL+aaginOFlXxbVMH3xeWcLynjh9JSfior4UJ5MT9XFHGxqpBLy5fxS3U+l2vy+HVFLldW"
        "5nC1Lpvf6jO51pDB743pXG9K44/mVG60LOXP1mRutiVxqz2RvzoSuN0Vz9/dcdzpjeVuXwx3"
        "B6K5NxjF/aHF/DMcyZQugiklnH/XhmEYDcXwcAjGdcFMPxLE9IZATBsDmHncn5kxX2af9GF2"
        "03zmxr2Z2+yJeYsH5q3umJ+VsTynxbJdwrJDg3WnK9YJF6wvuWDb5Yxtt/iquFecdEHdJ+53"
        "RT2gQT0ooR6SUQ+7ob7lgfqOF+oRb9SjPqjv+6EeC8B2fAG2j0KwnQjFdjIc26cRWE9FYf0i"
        "GuvpWKxn4rGcTcTydQqWc2mYv8vAfD6buR/zmLtQwOzFYmYvlTFzuZKZK9WYrtZiutaA6XoT"
        "0zdamb7ZjvFWN8bb/RjvDGG4p8dwfxTD1HoMho0YjWMYTeNMzzzN9Ow2TOYdzFgmmLXuwmzb"
        "g0WdxPrfflTe4H+CijsF"),
    "magma": (
        "eNoNwwlQVGUAwHFAThF234KEhIQEGiIRQQQiQoQRZmhqarTcIPd9syy7DzWPyMjIvDIZhkwy"
        "hiHzyBjKsXIcHSvHsnLM0RwzzcxMQ977/n2/mZ+DgzOODi44OrrK7jg5euDk5Cl7MWmSQTbh"
        "7OyLi7Mfri7+cgBuroG4uwXh4RbMZPcQPD1CmeIxE6/J4Xh7RmD0jESZEoXJKxofr1h8veOY"
        "6h2PnyERf0MS04zJBBhTCTSmMV1JJ0jJIFh5gRlKJiHKEkJNywgzvcws0yrClSxmK2bmKLlE"
        "KvlEKYVEK8XEGEuINZYRZ6wg3lhJgqGaREMtSYY6kg31pBgaSTU0kWZoZoGxhXRjKxnyQmMb"
        "i5R2MhULi00WXjJ1sNSng+U+Vlb4Wlk5tZNX5Cy/Tsx+NrIfspHrbyPP307BNDtFAXaK5ZKH"
        "7ZQGqpTLFdNVquTqIJXaR1Tq5YZglaYZKs1ya4hKW0gXlke76JA7Q7uwh3WhhqmsmamyVn5t"
        "lsoGeeNjKq+Hq3TLm2er9MhvRai8HWGnd46drfK2SDvb5Z2P29gl746ysUfue6KTfnkgupMP"
        "oq18+KSVwRgrH8V08HFsB0OxFoafsjAifxLXzqfyoafbOCx/Ft/K5wmtjCa0MDa3hS/mNnMs"
        "sYnj85r4al4j3yQ1cGJ+Ayfn13MquY7TKXWcSanl22dq+D61hrPPVnMurYofFlRyXv7puQp+"
        "SS/nwvNlXMwo5deFpVxaVMLlF1dzJbOY3xYXcXVJEdeWFvL7sgKuLy/gjxX53FiZx81VefyZ"
        "lcutV3P4KzuH27k5/J2XzZ0CucjMP8Vm7pbIZWb+rTBzr1KuNnO/Vq4381+j3GxmvDWb8TbZ"
        "ks0Daw4PbLKay8QaeV0eE+vz0TbKmwrQugvRNheh9RSjb1mN3luCvrUUfVsZ+o5y9J0ViPcq"
        "Ee9XIfqqEf01iIE6xN56xL4GxGAjYn8zYqgFMdyKGGlHHLAgDnYgDnUijtgQR1XEaBdibC3i"
        "y3WIY+sRxzcgvt6EONGNOPkG4tSbiNM9iDNbEN/1Is6+gzj3LuLH7YjzO9B/3oV+YTf6xT3o"
        "l/rQL/ejXxlAv7oX/do+9OuD6Df2o90cQrs1jHZ7BO3OAbS7B9HuHUa7fwRt/CjaxCiaPsb/"
        "YDdfJg=="),
    "turbo": (
        "eNoFwQlMlQUAwPF9j1M8Q83HfYUYQgi8m5sH7w3ZWGQ6WZrZwcbSnDGdx3DYMByUihnJcBRF"
        "I4piEEkYkcQIlEhCEIEI5JA45HzA4x3fv99vj3MEYdu1hEv3InNLRe55EIXPEZQvpKMKOI46"
        "MBNN8FkiQrKJDPuQKHk+0aoCYiI+Iyb6FrGxXxKnLSdOV0l8UjXxyT+hTblDQupvJLzaTMKB"
        "VhLT2kk89IDE1x+iO/oI3dv96NIH0WUMo3t3FP17T9GfnESfOY3+9Cz6M/Pozy+iyzKgy15B"
        "94ER3SUTulwziXkWEj+yknBVRFsgEn8D4gohtgiii0WiSkQivrCi+cqC6mszym9MyL8zEv79"
        "KqFVy4TUGHipdpGgunkC62fZ1TBNQOMk/ncn8Gsew7dlBO/WIbzuDeLZ3o97x2PcOntw7erC"
        "tbsTl54OpL33kfa1IR1oQTr4O9J/7yId/hWXkV9wGa3Hdew27k9r8ZiowWuyCu+pSnynv8V/"
        "ppyA2TIC50oJmi8hZKGYsMWbyJduoDIUELl8hZiVPLSrueiMOew1ZpOylsUrpnPsN50mzZzJ"
        "YcsJjlqO8Y41gwxrOsfFNzkpHuGUeIizYhpZHCCbfeSQymVSyCeZqyRxHT2FYgJFYjy3xFg+"
        "t8ZQao2izBJJuUVDhVlNpVlFlUlJ9ZqCWqOCulU59StyGpZlNBpkNC3JaF6Q8ce8jLY5Ge3P"
        "ZHTMyOicktE1Kad7Qk7vuJy+MQUDIwoGh5UMDSl5MqhkdEDFeJ+KiV41kz1qph+qmflbw+wD"
        "DXMdGhbaNSze02Bo1bDcomGlWcNqkwZjo5q1BjWmO2rMP6sw31Zi+VGBpVqB9Qc51koZYkU4"
        "YnkYYlkoYukexJIQxOJgxKIgxMLdiJ8EIl57EevHAVjzdmLJ9ceS44f5oi/mCz6YznuxdsaT"
        "tVMeGN93Z/WEKyvHXFjOkGJI38HSW9tZfGMbC4e3Mv+aM3MHn+PZ/i3M7NvM9MubmErZyH/J"
        "G5hI2sC4fj1jiU6MaJ14EreOoRhHBqMc+SfCgX61A4+V9jyS29MdbkdXqB2dIXb8FWzLn7tt"
        "uR9oS9suG1p22tDsb0OTn4RGHwkN3hLqPSXUeUiodROocRWokgpU7hCoeF6gfJtA2VaBUmeB"
        "ki0CxZsFbm4S+HSjwPX1AlecBPLXSbjsKOGSg4SL9hIu2Ek4Z2vD/8Iihi4="),
    "cividis": (
        "eNolw2dsVmUYgOHjDxN/mJgYY4wxRgVBQEDooJTS0tKWtpTuvfd8z/j2+dh7U/ZeZRQoG9m7"
        "7CKbMmQPAVHjjitqb5/GK7m0j5LQOiWjdU5F+zhdZqB1yULrmoP2Sa7MR+tWiNa9WJai9ShD"
        "+7RCVqH1rEHrVScVWm8d7TNTWmh9Ojp4pa+DVwMcvBZg8XqgxRtBFm/Kt4It3u5n8U4/k3dD"
        "TN7rb/J+qMkH8sMBBp3CDDrLLgMNuoYbdIsw6B6h02OQTs9InV6yd5ROn8E6fWVAtE5gjCJI"
        "BscqQoYo+scpQuWAeEVYgmKgDB+qiEhUDJKRwxRRSYrBMjpZEZOiiE1VDJFxaYr4dEWCHJqh"
        "SMxUDJNJWYrkbEWKTM3RScvVSc/TyZCZ+bJAJ0tmF+rkFOnkFhnkFRvklxgUlBoUyqIyWW5S"
        "LEsqTEorTcpkeZVFRbVFZc3/q2otqusc1Mjaegd1ykG97kR1NJzophPDdGFaLiyHC4fTjbOj"
        "y43L7cEtPR4PXq8Xn6+jD9v24ff7GD7cZoQcOcJm1Eib0R1H2YwZbTN2jM04OX6snwnj/Ewc"
        "72eSnDzBz5SJNlMn2UyT0yfbzJhiM3OqzSzZMM1m9nSbOTNs5sp5M+Usm/kNNgsafCyc7WPR"
        "HB+L5/pYMs/HUrlsvpflC7ysWOhlpVy1yMvqxR4al3hYs9TDWrlumZv1y900rXCzQW5c6WLT"
        "KhfNq11sbnSxpdHJ1jVOtq11sn2dgx3rHexscrCryWL3Bos9G032bjLZ12yyv9ngwGaDg1t0"
        "Dm3VObxN58h2xVF5bEc9x3fW07KrjhOf13Fydy2n5Ok9NZzZW8PZfdWc219N64Eqzh+s5IK8"
        "eKiCS4fLuXyknCtHy7h6rIxrx0u53lJCW0sxN04Uc/NkEbdOFXL7dAF3zhRw92w+987lcb81"
        "lwetOTw8n8OjL7J5fCGLJxczeXopg2eX03l+JY0XV1P5+loKL68n801bEt+2JfLdjaF8fzOB"
        "H27F8+PtOH76Mpaf78Twy91ofr0XxW/3I/n9QQR/PAznz0dh/PU4lL+fhPDP02D+/SqQ9mfy"
        "eRDtL4JpfxnCf03GYvg="),
    "jet": (
        "eNpl031IU1EcxvGDiCgJBgvJkIwsSTAYKKI0aGBYRoZkSUmDgSIiSgODhVSMkspoYCImaUxo"
        "oFRGDbEXKxMGjtBQEg0N7WWkZEqDJUPFp+//cfnA5d5zfud54F5jPDKmGS3wog0d6IIPfvSh"
        "HwEMYgjDCCKEcUxiGrNYwA8sYQURrGEd+l88EpGM7diBnUjHHuzDAeTAijwUwAY7juAYTqAM"
        "p3EW5+FENWpRDxcu4hIuw4Nm3MIdtKIdnehGD/zowxM8wwBe4g3eI4gQxjCBKXzGly2Zrxsy"
        "4ZjilqJK+B1R0p9VJUeXlRJblGUzrFR9U5rmla45ZWhGmZpSliaVrY/K0QdZNapcBZWvERXq"
        "nWx6LbteqEgDKtZzlahfpXqkMvWqXH5VqEeVeiCH7supe6pSu2rUqjp51aDbcummGnVdbnnU"
        "pCtcTdy5edLIGxcrGlhZx44adlYxwckkBxMrmVzBCeWcVMaJpZxcQoJikhSRyE4yGwkLSZpP"
        "4lySW2mQQ5NsGmXRLJOGGTRNp3EazVMVlkWLStGykrWqJEU2ExSNxSn212gjYrS1wgfyCz/x"
        "HfOYwww+YQJjCCGIEbzFKwwigKd4jF48hA/d6EQ77sKLFtzANVxFE9xoxAXUoxbVcMKBcziD"
        "UziJ4ziKIhzGIRQgD1YcRDb2Yy92YxdSYTFaTzFa22YUSTRaiTda4gcJYwGzmMYkxhFCEMMY"
        "wiAC6Ecf/PChCx1ogxctaIYH/wAAxHJa"),
    "twilight": (
        "eNod02dX02cAhvHPkABSrNVaT/XY9lgVlU3LEEFGHsIeSUAjo1AqWIooFosFFSnlYEHKQQql"
        "DFnKENmBQCAhhD0SNnyRq//ji9/b+351HdmOOJQcSPZsh+zaDtix7bNl3cdq3WNjc5e1jR1W"
        "1rdZWrNhWbViXtnEuLSBYXEd/cIauvlVRs3LDJmWGDAu0jezwDuDha4pC+36eVonzPw3Pkfj"
        "mIn6ERN1Q0b+HjRSPTDLy/4ZKvtmKO8xUPbWwPMuA886pyl+M01R6xSPm6colBT8q+dBg577"
        "9XryXuvJrZ3kXs0k2dWSqgmyKif4sWKCzHIdGX/oSC/VkfZsnNQSSfE4KUVj3CkcQ/toFG3B"
        "KLfzR7iVJ8kdJjlHkj1EUtYgSZmS9A8kpQ6gufMeza1+NEkSTR+ahF40cT1oYt6hjuxGrexC"
        "rehEHdqBOqQddWAb6oAW1H7NqHyaUHk3ovJsQOVeT6LraxKv1pJwuYaEi1XEX3hJ/NcVxJ0v"
        "J/bcC2LPlhJzppjo00VEnSok4mQByhP5hB/PReGUI7lLiGMGwcfSCHLQcsM+mQB7Nf528fjK"
        "Y/CRR/OdPBwvWRiesmDcZUG4yQJwkflzTeYr8eGKzBtnmSeX5e5csnPjor3LR5fsXHCWu3BF"
        "7vrRNZkbrhJ3mTseMg9p01Pa9pI+vPCTexMg/55AOx9u2vkSau+Hwt4fpcN1Ih0CiJbEHQsk"
        "0TEIjeNNkj8JRusUTKpTCOnHQ8n8NIyfToSR/ZmCn08q+OWUgvzPBQ9PC379QlB4RvDkS0Hx"
        "WcHTc4LS84KyrwTl3wgqLggqvxX8dUlQ7SyouSqodRHUuQnqPQQNXhJvQZOPoNlP0HJd0HZD"
        "8CZI0BEs6AwNp1uE81YZTk+kkt5oJX1xEbxPiGBAFckHTRSDyVEMaaMZTolhJD2W0Yw4xrLi"
        "Gb+bgC5HxUSumsk8DfoHyegLbjNVqGX6txQMv6dhKPmBmacZzLzIYrY8G2PFPYyVuZiq7mN6"
        "9ZC52kfM1T3G/M8T5htLmG96jqWlDEvbnyx0VLLYVc1i9yuWeutY7m9geaCJlcFWVofbWRvr"
        "Yl3Xw8ZkP5tTg1gNI1hnx7GZ9GyZDWzPG9lZMLOzaGF3eZm91VX21zbYX7dysLHFweY2h9Zd"
        "yT5HUuNHUutHUvP/AxlCf+g="),
    "RdYlBu": (
        "eNoFwQlM1XUAwPHWWqu11lprtdZaa+3/18yMREQQBJRUJJEI8SAlTMmIPCJjTGPMyGSMkQdI"
        "hBwKIkdcIj2JW+QMAfHFfd/weMA7ee/9f98+n6xnJO48K3H3OYm85yUKXpAofFGi+CWJ0pcl"
        "yl6RKH9VQvWaRMXrEpVvSFS9KVPzlkzd2zIP35F59K5M03syLe/LtEky7WtkOtbKdK2T6V4v"
        "o94g02O3hl77tfQ5fEC/4zoGnD9k0GU9Q24fMeKxgdEdHzO2047x3RuZ8LZncu8mpvY5MO23"
        "mVl/R+YCtjB/yImFQGc0R7ey+JUr2mPbWD7hxso37uhCPdCHbUd/egeGs54YftyJ4addGCN3"
        "YzzvhTFqD6Zob0y/7MX8qw/my/swx/myGv85q7/7sXrVH0vifiw3ArCkHMCaehBr+mGstwKx"
        "ZX2JLecIttyjKAVBKIXBKMVfo5SeQCkLQSk/iaIKRakIQ6k8hVJ9BqX2B5T6cJSGcyiNEYim"
        "SETLeUTbz4j2KERHNKLrIqI7BqG+hOi5jOiLRQzEIYbiESMJiNEriLFriIlExGQSYioZMZ2C"
        "mE1FzKUh5jMQC5kIzW2ENhuWcmA5F1byQVcAhkIwFoOpFMxlYCkHqwpsD0D5B0QVghoUUYdN"
        "NGBVGrEozZhtrZhs7RitHRisXeis3axY1Cxbella7Ue7OojGPMyCeYx50wRzpilmjTNMG+eZ"
        "MmiYNGiZ0C8zptczqjMyojMztGJiYNlE35KRHq0R9aKBbo2ezgU9j+d1/Duno3V2heaZFRqn"
        "l2mYWqJ+conaCS3V41oqxxapGNWgGtFwf3iBe0MLlAzOUzQwx1/9c+T3zZLbM0uOeobsp9Pc"
        "ejJFRuckaR0TpLaPk9I2RnLLKEnNI1xrHOZKwxAJ9YPE1w0QV9NPbFUflyp7iano5aKqh+jy"
        "/4i6r+bCvadElnQTUfSEc4VdhBd0cjavg9N3H/N9djtht9sIzWzlZHoLITebOZ7SxLHkRoKT"
        "HhF0/SFHrtYTmFDHofhaDsTVEBBbjf9vVfjFVOJ7sQKf6Ad8FqViz4W/8YosZ1fEfT49V4Zn"
        "eCk7zpSw/VQxHt8V4f5tIe4hBbgdz2dbcB6uQbm4HsnB5fAdth7Mxnl/Fk5f3MbJN5MtPhk4"
        "eqez2SsNh503cfD8k00eKdi7/cFGl2Q2OifxiWMidg7X+R8kp/G+"),
    "rainbow": (
        "eNoN048zngUAwHFtS1SWNSdKszlns7NI096mifUey816j+VYwr2N08xyOA3NsZObkmVKypTc"
        "zNwkNzPJTpIk78zMyBgxQl5e874v7+/n2/P5Hz55VpC7ET62hmxbOG0HmfaQsRXSHCHVGU65"
        "wElXOOEmkOQhkOgpcNxLQO4tEO8rEOsnECOxcMzfQlSAhcggC0elFsJDzMhCzRwJM3NYZiY0"
        "wsShSBPB0SakMSYOxhkJlBsJSDDyepKB15INSFIMvJqqZ2+6npcz9fhk6XgpR4dXrg7P/HV2"
        "FazjUbiGe9EaO4q1bC/Rsq1Ug0uZBudyDU4Vahwr1ThUrbKlehX7mkdsrl3h6boVbOtV2DSo"
        "sG5cZlPTMo81L2HVomRDq5JNbYs80b6ITcd/PNm5gF3XAs90z2PfM8ezvXM49P3Lc4pZnPpn"
        "eX5ghhcHH+I6NM324WncRqZwH/2HnWOT7BqfZPfEBHsmH+A9NY7P9Bi+M2Psnb3PvrlRJPN/"
        "s39hhAOLw7yhHCZw6R4Hl4eQqu4SvDLIodU7hKoHCNPc5oimH5n2FuFrCo6uK4jU9RGl/4tj"
        "+l7eM/xJrLGHeOMfyE3dHDf9TqK5iyTzb5ywdJJi+ZVTQgepwk3ShHYyhF/IpI3T/Ew2rZzh"
        "Brm0kMd1ztJMAdcopIlz/MRnQiPFwo+UCA18IVzlgqWeLy1XKDfX8Y35MpWmWi6aLvGdsYZq"
        "4w/UGKq5pP+ey/oqrugucnW9koa1b2nUVtCk+ZprmnKuq7/ixmoZbSsXaFeVcnP5PB1LJXQq"
        "P6drsZjuhU/pmS+id+4citlCbs18wu3pAu5MneXuZD73JvIYGc/l/tgZxkdzeDCSzeRwFlND"
        "H/FwMJPZgQzm+tNZUKSh7EtlqfdDVD0pPOo+iborGW3nB6x3JGFoT8TUloC59X2EFjk0x0NT"
        "HDTGQkMM1L8LddFQGwU1kVD9DlRFQGU4VMig/G0oC4PSw1ASCsVvQVEIFAZDgRTy3xRDBUFO"
        "IGQFiJkOQLq/GGk/pEggeR8k+UHCKyD3hTgfiPGG6D0Q6QURu0HmCWE7IdQDQtxB6gZBOyBA"
        "TOi/DSRiSL8XwFfM6e0EXmJUTwfwENO6bQFXMbDLZnAWMzs+BVvF2PY2YCcmt30crMXwGzeA"
        "lRX/AyI90pk="),
}

_CACHE = {}


def frozen_lut(name):
    """冻结表命中返回 (256, 4) uint8 LUT，未知名返回 None。"""
    key = str(name or "")
    if key not in _DATA:
        return None
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    raw = zlib.decompress(base64.b64decode(_DATA[key]))
    lut = np.frombuffer(raw, dtype=np.uint8).reshape((LUT_SIZE, 4)).copy()
    _CACHE[key] = lut
    return lut

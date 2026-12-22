//! Original synthetic estuary. Uncompressed 24-bit BMP, bottom row first.
//! Both widths are multiples of four, so no row padding is necessary.
pub const RECIPE: &[u8] =
    b"box-v1: BMP24 256x192 -> 64x48, floor mean per channel over disjoint 4x4 tiles";
const WIDTH: usize = 256;
const HEIGHT: usize = 192;
const HEADER: usize = 54;

fn header(width: usize, height: usize) -> Vec<u8> {
    let mut bytes = vec![0; HEADER];
    bytes[..2].copy_from_slice(b"BM");
    for (offset, n) in [
        (2, HEADER + width * height * 3),
        (10, HEADER),
        (14, 40),
        (18, width),
        (22, height),
    ] {
        bytes[offset..offset + 4].copy_from_slice(&(n as u32).to_le_bytes());
    }
    bytes[26] = 1;
    bytes[28] = 24;
    bytes
}

pub fn scene() -> Vec<u8> {
    let mut bmp = header(WIDTH, HEIGHT);
    let fields = [
        [109, 142, 76],
        [66, 112, 72],
        [181, 164, 97],
        [123, 158, 96],
    ];
    for y in 0..HEIGHT {
        for x in 0..WIDTH {
            let grain = (((x * 31) ^ (y * 17) ^ (x * y)) % 16) as u8;
            let shore = 36 + x / 9 + (x % 88).abs_diff(44) / 2;
            let river = 81 + y / 3 + (y % 76).abs_diff(38);
            let [r, g, b] = if y < shore || x.abs_diff(river) < 5 + 350 / (y + 14) {
                [21, 78 + (y.min(80) / 2) as u8, 127]
            } else if y < shore + 3 || x.abs_diff(river) < 7 + 350 / (y + 14) {
                [211, 198, 151]
            } else if x < 35 + y / 5 || x > 217 + y / 9 {
                [39, 84, 57]
            } else if (x + y / 6) % 26 == 0 || y % 19 == 0 {
                [180, 173, 131]
            } else {
                fields[((x + y / 6) / 26 + 3 * (y / 19)) % fields.len()]
            };
            bmp.extend_from_slice(&[b + grain, g + grain, r + grain]);
        }
    }
    bmp
}

pub fn preview(source: &[u8]) -> Vec<u8> {
    // Only called on the pinned scene after the input digest check.
    let mut bmp = header(WIDTH / 4, HEIGHT / 4);
    for y in (0..HEIGHT).step_by(4) {
        for x in (0..WIDTH).step_by(4) {
            let mut sums = [0u16; 3];
            for row in y..y + 4 {
                let start = HEADER + (row * WIDTH + x) * 3;
                for (i, channel) in source[start..start + 12].iter().enumerate() {
                    sums[i % 3] += u16::from(*channel);
                }
            }
            bmp.extend(sums.map(|sum| (sum / 16) as u8));
        }
    }
    bmp
}

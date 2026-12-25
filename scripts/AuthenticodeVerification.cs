using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.Pkcs;

namespace YTDownloader.Release
{
    // Verify the file's Authenticode digest and embedded CMS signature without
    // changing certificate stores or conflating cryptographic validity with trust.
    public static class AuthenticodeVerification
    {
        private const string IndirectDataOid = "1.3.6.1.4.1.311.2.1.4";
        private const string Sha256Oid = "2.16.840.1.101.3.4.2.1";
        private const uint Encoding = 0x00010001;
        private const uint DecodeAlloc = 0x00008000;

        [StructLayout(LayoutKind.Sequential)]
        private struct Blob { public uint Length; public IntPtr Data; }

        [StructLayout(LayoutKind.Sequential)]
        private struct Algorithm { public IntPtr ObjectId; public Blob Parameters; }

        [StructLayout(LayoutKind.Sequential)]
        private struct Attribute { public IntPtr ObjectId; public Blob Value; }

        [StructLayout(LayoutKind.Sequential)]
        private struct IndirectData
        {
            public Attribute Data;
            public Algorithm DigestAlgorithm;
            public Blob Digest;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct SubjectInfo
        {
            public uint Size;
            public IntPtr SubjectType;
            public IntPtr File;
            [MarshalAs(UnmanagedType.LPWStr)] public string FileName;
            public IntPtr DisplayName;
            public uint Reserved1;
            public uint InternalVersion;
            public IntPtr Provider;
            public Algorithm DigestAlgorithm;
            public uint Flags;
            public uint EncodingType;
            public uint Reserved2;
            public uint CapiSettings;
            public uint SecuritySettings;
            public uint Index;
            public uint UnionChoice;
            public IntPtr AdditionalInfo;
            public IntPtr ClientData;
        }

        [DllImport("crypt32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CryptSIPRetrieveSubjectGuid(string fileName, IntPtr file, out Guid subject);

        [DllImport("crypt32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CryptSIPGetSignedDataMsg(ref SubjectInfo subject, out uint encoding, uint index, ref uint length, byte[] data);

        [DllImport("crypt32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CryptDecodeObjectEx(uint encoding, string type, byte[] encoded, uint encodedLength, uint flags, IntPtr decodeParameters, out IntPtr decoded, ref uint decodedLength);

        [DllImport("crypt32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CryptSIPVerifyIndirectData(ref SubjectInfo subject, IntPtr indirectData);

        [DllImport("kernel32.dll")]
        private static extern IntPtr LocalFree(IntPtr memory);

        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CryptAcquireContext(out IntPtr provider, string container, string providerName, uint providerType, uint flags);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CryptReleaseContext(IntPtr provider, uint flags);

        public sealed class Result
        {
            public string Subject;
            public string Thumbprint;
            public string FileSha256;
            public string DigestAlgorithm;
            public bool FileDigestVerified;
            public bool CmsSignatureVerified;
        }

        private static void NativeFailure(string operation)
        {
            int error = Marshal.GetLastWin32Error();
            throw new CryptographicException(operation + " failed (0x" + unchecked((uint)error).ToString("X8") + ").");
        }

        public static Result Verify(string path, string certificateThumbprint)
        {
            path = Path.GetFullPath(path);
            string extension = Path.GetExtension(path);
            if (!String.Equals(extension, ".exe", StringComparison.OrdinalIgnoreCase) &&
                !String.Equals(extension, ".ps1", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("Only embedded Authenticode signatures in .exe and .ps1 files are supported.");

            Guid subjectType;
            IntPtr subjectTypeMemory = IntPtr.Zero;
            IntPtr indirectMemory = IntPtr.Zero;
            IntPtr provider = IntPtr.Zero;
            // Deny writes and replacement throughout signature verification and
            // whole-file hashing, so the returned checks describe the same file.
            using (FileStream fileLock = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                try
                {
                    if (!CryptSIPRetrieveSubjectGuid(path, IntPtr.Zero, out subjectType)) NativeFailure("CryptSIPRetrieveSubjectGuid");
                    subjectTypeMemory = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(Guid)));
                    Marshal.StructureToPtr(subjectType, subjectTypeMemory, false);
                    SubjectInfo subject = new SubjectInfo();
                    subject.Size = (uint)Marshal.SizeOf(typeof(SubjectInfo));
                    subject.SubjectType = subjectTypeMemory;
                    subject.File = new IntPtr(-1);
                    subject.FileName = path;
                    // PowerShell's SIP requires a SHA256-capable provider. The
                    // verification-only context never opens or creates keysets.
                    if (!CryptAcquireContext(out provider, null, null, 24, 0xF0000000)) NativeFailure("CryptAcquireContext(PROV_RSA_AES)");
                    subject.Provider = provider;
                    uint encoding;
                    uint signatureLength = 0;
                    if (!CryptSIPGetSignedDataMsg(ref subject, out encoding, 0, ref signatureLength, null)) NativeFailure("CryptSIPGetSignedDataMsg(size)");
                    if (signatureLength == 0 || signatureLength > 16 * 1024 * 1024)
                        throw new CryptographicException("The embedded signature has an invalid size.");
                    byte[] signature = new byte[signatureLength];
                    if (!CryptSIPGetSignedDataMsg(ref subject, out encoding, 0, ref signatureLength, signature)) NativeFailure("CryptSIPGetSignedDataMsg");
                    if (signatureLength != signature.Length) Array.Resize(ref signature, (int)signatureLength);

                    SignedCms cms = new SignedCms();
                    cms.Decode(signature);
                    if (cms.ContentInfo.ContentType.Value != IndirectDataOid)
                        throw new CryptographicException("The signature does not contain Authenticode indirect data.");
                    if (cms.SignerInfos.Count != 1)
                        throw new CryptographicException("Exactly one embedded signer is required.");
                    SignerInfo signer = cms.SignerInfos[0];
                    if (signer.Certificate == null || !String.Equals(signer.Certificate.Thumbprint, certificateThumbprint, StringComparison.OrdinalIgnoreCase))
                        throw new CryptographicException("The embedded signer does not match the pinned certificate thumbprint.");
                    if (signer.DigestAlgorithm.Value != Sha256Oid)
                        throw new CryptographicException("The CMS signature must use SHA256.");
                    // true verifies the signature mathematically without claiming
                    // that Windows trusts the signer's certificate chain.
                    cms.CheckSignature(true);

                    byte[] content = cms.ContentInfo.Content;
                    uint indirectLength = 0;
                    if (!CryptDecodeObjectEx(Encoding, IndirectDataOid, content, (uint)content.Length, DecodeAlloc, IntPtr.Zero, out indirectMemory, ref indirectLength))
                        NativeFailure("CryptDecodeObjectEx(SPC_INDIRECT_DATA)");
                    IndirectData indirect = (IndirectData)Marshal.PtrToStructure(indirectMemory, typeof(IndirectData));
                    if (Marshal.PtrToStringAnsi(indirect.DigestAlgorithm.ObjectId) != Sha256Oid || indirect.Digest.Length != 32)
                        throw new CryptographicException("The Authenticode file digest must use SHA256.");
                    subject.DigestAlgorithm = indirect.DigestAlgorithm;
                    subject.EncodingType = encoding;
                    if (!CryptSIPVerifyIndirectData(ref subject, indirectMemory)) NativeFailure("CryptSIPVerifyIndirectData");

                    string hash;
                    using (SHA256 sha = SHA256.Create())
                        hash = BitConverter.ToString(sha.ComputeHash(fileLock)).Replace("-", "").ToLowerInvariant();
                    return new Result {
                        Subject = signer.Certificate.Subject,
                        Thumbprint = signer.Certificate.Thumbprint,
                        FileSha256 = hash,
                        DigestAlgorithm = "SHA256",
                        FileDigestVerified = true,
                        CmsSignatureVerified = true
                    };
                }
                finally
                {
                    if (indirectMemory != IntPtr.Zero) LocalFree(indirectMemory);
                    if (subjectTypeMemory != IntPtr.Zero) Marshal.FreeHGlobal(subjectTypeMemory);
                    if (provider != IntPtr.Zero) CryptReleaseContext(provider, 0);
                }
            }
        }
    }
}

import React from 'react';

export default function About() {
  return (
    <div className="min-h-screen w-full bg-gradient-to-br from-[#181c31] via-[#22304f] to-[#3a245e] flex flex-col items-center">
      <main className="flex flex-col items-center w-full flex-1 mt-24 px-4">
        <h1 className="text-5xl md:text-6xl font-extrabold mb-8 text-center text-white drop-shadow-xl tracking-wider animate-fade-in">
          About <span className="bg-clip-text text-transparent bg-gradient-to-r from-[#4f8cfb] to-[#a770ef]">CredChain</span>
        </h1>

        <div className="bg-white/15 backdrop-blur-lg rounded-3xl shadow-[0_0_40px_#4f8cfb40] px-8 py-6 max-w-3xl mx-auto mb-16 border border-[#4f8cfb]/30 hover:shadow-[0_0_60px_#a770ef70] transition-all duration-500">
          <p className="text-lg md:text-xl text-white text-center font-medium leading-relaxed">
            <span className="text-[#a770ef] font-bold">Our Mission:</span> 
            <br />
            CredChain exists to end financial exclusion for India's gig workers, low-income, and irregular earners. 
            We build fair credit scores using 5-6 key data points—like gig app earnings, utility bills, rent history, employment verification, and mobile recharge history—so banks can safely lend to people ignored by CIBIL.
            <br /><br />
            <span className="text-[#4f8cfb] font-bold">For Banks & Lenders:</span>
            <br />
            Our AI analyzes these key financial behaviors to predict repayment capability, turning high-risk "unbankables" into profitable customers. We help banks reduce risk while fulfilling their financial inclusion mandate.
            <br /><br />
            <span className="text-[#a770ef] font-bold">For Users:</span>
            <br />
            We help you escape loan sharks using your real financial behavior:
            <ul className="mt-2 list-disc list-inside text-[#b8cfff] text-base">
              <li>Utility bill payments</li>
              <li>Gig app earnings</li> 
              <li>Rent history</li>
              <li>Employment verification</li>
              <li>Mobile recharge history</li>
            </ul>
          </p>
        </div>
      </main>
      {/* Footer */}
      <footer className="w-full bg-[#14182b] text-gray-300 py-8 px-4 mt-12">
        <div className="max-w-5xl mx-auto flex flex-col md:flex-row md:justify-between items-center gap-6">
          {/* Links */}
          <div className="flex flex-col md:flex-row md:gap-8 items-center gap-2">
            <a href="/about" className="hover:text-[#a770ef] transition">About</a>
            <a href="/faq" className="hover:text-[#a770ef] transition">FAQ</a>
            <a href="/privacy" className="hover:text-[#a770ef] transition">Privacy Policy</a>
            <a href="/terms" className="hover:text-[#a770ef] transition">Terms</a>
          </div>
          {/* Contact Info */}
          <div className="text-center">
            <div>
              <span className="font-semibold">Email:</span>{" "}
              <a href="mailto:support@credchain.com" className="text-[#a770ef] hover:underline">
                support@credchain.com
              </a>
            </div>
            <div>
              <span className="font-semibold">Phone:</span>{" "}
              <span className="text-[#4f8cfb]">+91-90000-00009</span>
            </div>
          </div>
          {/* Copyright */}
          <div className="text-center text-sm text-gray-400 mt-4 md:mt-0">
            © {new Date().getFullYear()} CredChain. All rights reserved.
          </div>
        </div>
      </footer>
    </div>
  );
}
